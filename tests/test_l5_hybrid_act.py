"""L5 HYBRID ACT (src/l5_hybrid_act.py + Engine._hybrid_act_*): scopes,
hand-computed plans, every gate still refusing, the no-exposure invariant,
the taker permission, GROW/SELL never acting, and empty flag == shadow."""
import ast
import inspect
import json
import subprocess
import textwrap
from decimal import Decimal as D
from pathlib import Path

import pytest

from src import l5_hybrid_act as A
from src import l5_hybrid_shadow as HS
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_final_gate import g, sent, S1  # noqa: F401

POS = {"YES": D(10), "NO": D(0)}
COST = {"YES": D("6.00"), "NO": D(0)}
BOOK = HS.book_from_yes([("0.65", 10)], [("0.67", 10)])
ALL = frozenset(A.SCOPES)


def acts(capsys):
    pre = "PMUS_TWO_SIDED "
    out = []
    for l in capsys.readouterr().out.splitlines():
        if l.startswith(pre):
            r = json.loads(l[len(pre):])
            out.append(r)
    return out


# ------------------------------------------------------------- the flag
def test_scope_parsing_and_default_empty(monkeypatch):
    assert A.scopes({}) == frozenset()
    assert A.scopes({A.ENV: ""}) == frozenset()
    assert A.scopes({A.ENV: " Hold, maker_complete ,bogus,GROW,sell"}) == \
        frozenset({"hold", "maker_complete"})
    assert A.unknown_scopes({A.ENV: "hold,GROW,sell"}) == ["GROW", "sell"]
    assert M.L5_HYBRID_ACT_SCOPES == frozenset()      # deployed default
    c = A.config({})
    assert c["taker_max_usd"] == D("0.10") and c["min_interval_s"] == 10


def test_rate_limit_per_market():
    rl = A.RateLimit(10)
    assert rl.allow("a", 100.0) and not rl.allow("a", 105.0)
    assert rl.allow("b", 105.0) and rl.allow("a", 110.0)
    assert rl.limited == 1


# --------------------------------------------------- hand-computed plans
def test_taker_hand_computed_full_gap():
    r = HS.evaluate(POS, COST, book=BOOK)
    assert r["chosen"] == "TAKER_COMPLETE"
    assert r["max_completion_price_taker"] == D("0.38")
    p = A.plan(r, POS, COST, ALL, taker_permitted=True, taker_max_usd="10")
    # 10 @ 0.38: fee 0.0695*10*.38*.62 = 0.1637 -> 0.16;
    # floor = 10 - 6 - 3.80 - 0.16 = 0.04 >= 0
    assert p["act"] == "taker_complete" and p["px"] == D("0.38")
    assert p["qty"] == 10 and p["floor_after_gross_fee"] == D("0.04")
    assert p["post_only"] is False and p["stage"] == "two_sided_exit"
    assert p["notional_usd"] == D("3.80")
    assert p["gap_before"] == 10 and p["gap_after_full_fill"] == 0


def test_taker_default_cap_refuses_large_leg():
    r = HS.evaluate(POS, COST, book=BOOK)
    p = A.plan(r, POS, COST, ALL, taker_permitted=True)
    # 0.10 / 0.38 = 0.26 -> 0 contracts
    assert p["act"] is None and p["why"] == "qty_below_min_after_caps"


def test_taker_partial_by_exit_cap_has_negative_floor_and_refuses():
    r = HS.evaluate(POS, COST, book=BOOK)
    p = A.plan(r, POS, COST, ALL, taker_permitted=True, taker_max_usd="10",
               taker_caps={"exit_max_taker_qty": D(5)})
    # 5 @ 0.38: fee 0.0695*5*.38*.62 = 0.0819 -> 0.08;
    # floor = min(10, 5) - 6 - 1.90 - 0.08 = -2.98
    assert p["act"] is None
    assert p["why"] == "floor_after_taker_fee_negative:-2.98"


def test_taker_small_leg_inside_default_cap():
    pos, cost = {"YES": D(1), "NO": D(0)}, {"YES": D("0.60"), "NO": D(0)}
    # 1 @ 0.38: fee .0695*.38*.62 = .0164 -> .02; floor 1-.60-.38-.02 = 0
    # 0.39 -> fee .02, floor -0.01: max completion price 0.38
    bk = HS.book_from_yes([("0.70", 5)], [("0.72", 5)])   # NO ask 0.30
    r = HS.evaluate(pos, cost, book=bk)
    assert r["max_completion_price_taker"] == D("0.38")
    assert r["chosen"] == "TAKER_COMPLETE"
    p = A.plan(r, pos, cost, ALL, taker_permitted=True, taker_max_usd="0.40")
    assert (p["act"], p["px"], p["qty"]) == ("taker_complete", D("0.38"), 1)
    assert p["floor_after_gross_fee"] == D("0.00")
    # 0.38 notional > the 0.10 default: refused
    p = A.plan(r, pos, cost, ALL, taker_permitted=True)
    assert p["act"] is None


def test_taker_refused_without_taker_permission():
    r = HS.evaluate(POS, COST, book=BOOK)
    p = A.plan(r, POS, COST, ALL, taker_permitted=False, taker_max_usd="10")
    assert p["act"] is None
    assert p["why"] == "taker_not_permitted:recovery_taker_off"
    p = A.plan(r, POS, COST, frozenset({"maker_complete"}),
               taker_permitted=True, taker_max_usd="10")
    assert p["why"] == "scope_off:taker_complete"


def _maker_rec(px="0.33", qty=10, gap=10, side="NO"):
    return {"chosen": "MAKER_COMPLETE", "deficit_side": side, "gap": D(gap),
            "target_floor": D(0), "theta": D("0.0695"),
            "max_completion_price_taker": D("0.38"),
            "alternatives": [
                {"alternative": "HOLD", "score": D("-0.90")},
                {"alternative": "MAKER_COMPLETE", "price": D(px),
                 "qty": D(qty), "score": D("1")}]}


def test_maker_hand_computed_and_no_exposure_invariant():
    # maker max for floor 0 (no fee): 10 - 6 - 10p >= 0 -> p <= 0.40
    from src import pmus_l5_payoff as PO
    mm = PO.max_completion_price(POS, COST, 0, taker=False)
    assert mm["max_price_gross"] == D("0.40")
    p = A.plan(_maker_rec(), POS, COST, ALL, taker_permitted=False,
               maker_max_px=mm["max_price_gross"])
    assert (p["act"], p["side"], p["px"], p["qty"]) == \
        ("maker_complete", "NO", D("0.33"), 10)
    assert p["post_only"] is True and p["stage"] == "two_sided_complete"
    assert p["gap_after_full_fill"] <= p["gap_before"]
    # above the maker max: refused
    p = A.plan(_maker_rec(px="0.41"), POS, COST, ALL, taker_permitted=False,
               maker_max_px=D("0.40"))
    assert p["act"] is None and p["why"].startswith("maker_px_above_max")
    # qty never above the gap
    p = A.plan(_maker_rec(qty=50, gap=10), POS, COST, ALL,
               taker_permitted=False, maker_max_px=D("0.40"))
    assert p["qty"] == 10
    for q in range(0, 11):
        assert A.gap_after_buy(POS, "NO", D(q)) <= 10


def test_real_evaluate_maker_choice():
    # a deep-in-the-money lone leg where resting is preferred: check the
    # plan follows the record whatever it chose, and only within scope
    r = HS.evaluate(POS, COST, book=BOOK,
                    cfg={"maker_fill_prob": D("1"), "adverse_allowance": 0})
    m = next(a for a in r["alternatives"]
             if a["alternative"] == "MAKER_COMPLETE")
    # fill p 1, no adverse: maker 10 @ 0.33 floor 0.70 beats taker 0.34
    assert m["floor_full"] == D("0.70") and r["chosen"] == "MAKER_COMPLETE"
    p = A.plan(r, POS, COST, frozenset({"maker_complete"}),
               taker_permitted=False, maker_max_px=D("0.40"))
    assert (p["act"], p["px"], p["qty"]) == ("maker_complete", D("0.33"), 10)
    p = A.plan(r, POS, COST, frozenset({"hold"}), taker_permitted=True,
               maker_max_px=D("0.40"))
    assert p["act"] is None and p["why"] == "scope_off:maker_complete"


@pytest.mark.parametrize("name", ["GROW_LOCKED", "GROW_ASYMMETRIC", "SELL",
                                  "OPEN_PAIR", "ENTER_YES", "ENTER_NO"])
def test_grow_and_sell_never_act(name):
    rec = _maker_rec()
    rec["chosen"] = name
    rec["alternatives"].append({"alternative": name, "price": D("0.30"),
                                "qty": D(5), "score": D(99)})
    p = A.plan(rec, POS, COST, ALL, taker_permitted=True,
               taker_max_usd="1000", maker_max_px=D("0.99"))
    assert p["act"] is None and p["why"] == "never_acts:%s" % name
    assert name in A.NEVER_ACT


def test_plan_can_only_return_the_two_completions():
    for ch in ("HOLD", "MAKER_COMPLETE", "TAKER_COMPLETE", "SELL",
               "ENTER_YES", "ENTER_NO", "OPEN_PAIR",
               "GROW_LOCKED", "GROW_ASYMMETRIC", "X"):
        rec = HS.evaluate(POS, COST, book=BOOK, grow_qty=5)
        rec["chosen"] = ch
        p = A.plan(rec, POS, COST, ALL, taker_permitted=True,
                   taker_max_usd="10", maker_max_px=D("0.40"))
        assert p["act"] in (None, "maker_complete", "taker_complete")
        if p["act"]:
            assert p["side"] == "NO" and p["qty"] <= 10


def test_hold_verdict():
    r = HS.evaluate(POS, COST, book=BOOK)
    assert r["chosen"] == "TAKER_COMPLETE"
    assert not A.hold_verdict(r, True)["suppress"]
    rec = _maker_rec()
    rec["chosen"] = "HOLD"
    rec["alternatives"][0]["score"] = D(2)
    v = A.hold_verdict(rec, post_only=True)
    assert v["suppress"] and v["engine_alternative"] == "MAKER_COMPLETE"
    # taker engine order with no TAKER_COMPLETE alternative: not suppressed
    assert not A.hold_verdict(rec, post_only=False)["suppress"]
    rec["hold_kind"] = "missing_input"          # not economic: keep
    assert not A.hold_verdict(rec, True)["suppress"]
    rec["hold_kind"] = "economic_or_risk"
    rec["alternatives"][0]["score"] = D(1)                 # tie: keep
    assert not A.hold_verdict(rec, True)["suppress"]


# ------------------------------------------------- engine: gates & hooks
def _lone(e):
    mk = e.b.m(S1)
    mk["pos"]["YES"], mk["cost"]["YES"] = D("1"), D("0.60")
    return mk


def _rec1(chosen="MAKER_COMPLETE", px="0.35"):
    return {"chosen": chosen, "deficit_side": "NO", "gap": D(1),
            "target_floor": D(0), "theta": D("0.0695"),
            "max_completion_price_taker": D("0.38"),
            "pos": {"YES": "1", "NO": "0"}, "cost": {"YES": "0.60",
                                                     "NO": "0"},
            "floor_now": D("-0.60"),
            "alternatives": [
                {"alternative": "HOLD", "score": D("5") if chosen == "HOLD"
                 else D("-1")},
                {"alternative": "MAKER_COMPLETE", "price": D(px),
                 "qty": D(1), "score": D("0.2")},
                {"alternative": "TAKER_COMPLETE", "price": D("0.38"),
                 "qty": D(1), "score": D("0.1")}]}


@pytest.fixture
def act(g, monkeypatch):
    e, v = g
    monkeypatch.setattr(M, "L5_HYBRID_ACT_SCOPES", ALL)
    rec = {"r": _rec1()}
    monkeypatch.setattr(M.Engine, "_hybrid_act_eval",
                        lambda self, slug, mk, bbo: rec["r"])
    return e, v, rec


def _run(e, v):
    mk = e.b.m(S1)
    return e._hybrid_act_lone(S1, mk, {"min_qty": D(1)}, v.bbo(S1), "NO",
                              D(1), None)


def test_engine_maker_complete_sends_through_place(act, capsys):
    e, v, _ = act
    _lone(e)
    assert _run(e, v) is True
    assert sent(v) == [(S1, "NO", "0.35", "1")]
    out = [r for r in acts(capsys) if r["kind"] == "L5_HYBRID_ACT"]
    assert out[-1]["kind_act"] == "maker_complete"
    assert out[-1]["order_id"] and out[-1]["chosen"] == "MAKER_COMPLETE"
    assert out[-1]["inputs"]["gap"] == "1"
    assert "engine_alternative" in out[-1]
    # rate limited: a second decision in the interval does nothing
    assert _run(e, v) is False and len(sent(v)) == 1


def test_engine_resting_completion_left_alone(act):
    e, v, _ = act
    _lone(e)
    mk = e.b.m(S1)
    assert e._hybrid_act_lone(S1, mk, {"min_qty": D(1)}, v.bbo(S1), "NO",
                              D(1), ("x", {})) is False
    assert sent(v) == []


@pytest.mark.parametrize("gate", ["lock", "campaign", "account", "halt",
                                  "latch", "daily"])
def test_engine_gates_refuse_every_act_order(act, monkeypatch, capsys,
                                             gate):
    e, v, rec = act
    _lone(e)
    if gate == "lock":
        monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    elif gate == "campaign":
        monkeypatch.setattr(M.Engine, "pilot_block",
                            lambda self: "pilot_loss_stop")
    elif gate == "account":
        monkeypatch.setattr(M.Engine, "account_risk_blocks",
                            lambda self, *a, **k: "ACCOUNT_RISK_CAPACITY")
    elif gate == "halt":
        monkeypatch.setattr(M.Engine, "shared_halt", lambda self: "HALT")
    elif gate == "latch":
        e.b.d["safety_latch"] = {"why": "t", "id": 1}
    elif gate == "daily":
        monkeypatch.setattr(M.Engine, "daily_stopped", lambda self: True)
    monkeypatch.setattr(M, "RECOVERY_TAKER", True)
    monkeypatch.setattr(M, "ALLOW_TAKER", True)
    for r in (_rec1(), _rec1("TAKER_COMPLETE")):
        rec["r"] = r
        e.__dict__.pop("_hact_rl", None)
        assert _run(e, v) is False
    assert sent(v) == []
    out = [r for r in acts(capsys) if r["kind"] == "L5_HYBRID_ACT"]
    assert [r["kind_act"] for r in out] == ["refuse", "refuse"]


def test_lock_one_blocks_act_order_inside_place_too(act, monkeypatch,
                                                    capsys):
    """Even if the act pre-check were bypassed, Engine.place refuses."""
    e, v, _ = act
    _lone(e)
    monkeypatch.setattr(M.Engine, "_hybrid_act_block",
                        lambda self, *a: None)
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    assert _run(e, v) is False
    assert sent(v) == []
    assert "place_refused_submission_lock" in capsys.readouterr().out


def test_engine_taker_refused_without_recovery_taker(act, monkeypatch,
                                                     capsys):
    e, v, rec = act
    _lone(e)
    monkeypatch.setattr(M, "RECOVERY_TAKER", False)
    monkeypatch.setattr(M, "ALLOW_TAKER", True)
    monkeypatch.setenv("PMUS_L5_HYBRID_TAKER_MAX_USD", "1")
    rec["r"] = _rec1("TAKER_COMPLETE")
    assert _run(e, v) is False and sent(v) == []
    out = [r for r in acts(capsys) if r["kind"] == "L5_HYBRID_ACT"]
    assert out[-1]["kind_act"] == "refuse"
    assert out[-1]["plan"]["why"] == "taker_not_permitted:recovery_taker_off"


def test_engine_taker_with_permission(act, monkeypatch, capsys):
    e, v, rec = act
    _lone(e)
    monkeypatch.setattr(M, "RECOVERY_TAKER", True)
    monkeypatch.setattr(M, "ALLOW_TAKER", True)
    monkeypatch.setenv("PMUS_L5_HYBRID_TAKER_MAX_USD", "0.40")
    rec["r"] = _rec1("TAKER_COMPLETE")
    # the pair cap (0.97) still applies: 0.60 + 0.38 = 0.98 is refused
    assert _run(e, v) is False and sent(v) == []
    assert "pair_cost_above_cap" in capsys.readouterr().out
    from src import pmus_rn1_replica as R
    monkeypatch.setattr(R, "PAIR_CAP", D("0.99"))
    e.__dict__.pop("_hact_rl", None)
    assert _run(e, v) is True
    assert sent(v) == [(S1, "NO", "0.38", "1")] and v.taker
    out = [r for r in acts(capsys) if r["kind"] == "L5_HYBRID_ACT"]
    assert out[-1]["kind_act"] == "taker_complete"
    assert out[-1]["plan"]["floor_after_gross_fee"] == "0.00"


def test_engine_default_taker_cap_refuses(act, monkeypatch):
    e, v, rec = act
    _lone(e)
    monkeypatch.setattr(M, "RECOVERY_TAKER", True)
    monkeypatch.setattr(M, "ALLOW_TAKER", True)
    rec["r"] = _rec1("TAKER_COMPLETE")                    # 0.38 > 0.10
    assert _run(e, v) is False and sent(v) == []


@pytest.mark.parametrize("name", ["GROW_LOCKED", "SELL", "HOLD",
                                  "OPEN_PAIR", "ENTER_YES", "ENTER_NO"])
def test_engine_grow_sell_hold_never_send(act, name):
    e, v, rec = act
    _lone(e)
    rec["r"] = _rec1(name)
    assert _run(e, v) is False and sent(v) == []


def test_hold_suppresses_engine_completion(act, capsys):
    e, v, rec = act
    _lone(e)
    rec["r"] = _rec1("HOLD")
    e.place(S1, "NO", D("0.35"), D("1"), "two_sided_complete")
    assert sent(v) == []
    out = [r for r in acts(capsys) if r["kind"] == "L5_HYBRID_ACT"]
    assert out[-1]["kind_act"] == "suppress"
    assert out[-1]["engine_alternative"]["stage"] == "two_sided_complete"
    # an opening is never touched by the hold scope
    e.place(S1, "YES", D("0.30"), D("1"), "rn1_open")
    assert len(sent(v)) == 1


def test_hold_does_not_suppress_when_hybrid_prefers_completion(act):
    e, v, rec = act
    _lone(e)
    rec["r"] = _rec1("MAKER_COMPLETE")
    e.place(S1, "NO", D("0.35"), D("1"), "two_sided_complete")
    assert sent(v) == [(S1, "NO", "0.35", "1")]


def test_hold_never_suppresses_under_halt(act, monkeypatch, capsys):
    e, v, rec = act
    _lone(e)
    rec["r"] = _rec1("HOLD")
    monkeypatch.setattr(M.Engine, "shared_halt", lambda self: "HALT")
    e.place(S1, "NO", D("0.35"), D("1"), "two_sided_complete")
    out = capsys.readouterr().out
    assert '"suppress"' not in out and "place_refused_shared_halt" in out


def test_hold_never_touches_act_own_orders(act, monkeypatch):
    e, v, rec = act
    _lone(e)
    rec["r"] = _rec1("HOLD")
    e.__dict__["_hact_inflight"] = True
    e.place(S1, "NO", D("0.35"), D("1"), "two_sided_complete")
    assert len(sent(v)) == 1


# --------------------------------------------- empty flag == pure shadow
def test_empty_flag_never_reaches_act_code(g, monkeypatch):
    e, v = g
    assert M.L5_HYBRID_ACT_SCOPES == frozenset()

    def boom(*a, **k):
        raise AssertionError("act code reached with empty flag")
    for n in ("_hybrid_act_eval", "_hybrid_act_hold", "_hybrid_act_lone",
              "_hybrid_act_block"):
        monkeypatch.setattr(M.Engine, n, boom)
    _lone(e)
    e.place(S1, "NO", D("0.35"), D("1"), "two_sided_complete")
    assert sent(v) == [(S1, "NO", "0.35", "1")]


def test_every_act_call_is_guarded_by_the_scope_flag():
    tree = ast.parse(Path(M.__file__).read_text())
    calls = []

    class V(ast.NodeVisitor):
        def __init__(self):
            self.stack = []

        def visit_If(self, n):
            self.stack.append(ast.unparse(n.test))
            self.generic_visit(n)
            self.stack.pop()

        def visit_Call(self, n):
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else None
            if name in ("_hybrid_act_hold", "_hybrid_act_lone"):
                calls.append((name, list(self.stack)))
            self.generic_visit(n)
    V().visit(tree)
    assert {c[0] for c in calls} == {"_hybrid_act_hold", "_hybrid_act_lone"}
    for name, stack in calls:
        assert any("L5_HYBRID_ACT_SCOPES" in t for t in stack), (name, stack)
    # the shadow hook is unchanged and still has no order path
    src = textwrap.dedent(inspect.getsource(M.Engine._hybrid_shadow))
    assert "place" not in {getattr(c.func, "attr", None)
                           for c in ast.walk(ast.parse(src))
                           if isinstance(c, ast.Call)}


def test_diff_vs_shadow_rc2_only_adds_flag_guarded_code():
    """Against the shadow RC2 (c2f19f1c8) the engine file only ADDS lines:
    no existing line removed or changed."""
    root = Path(M.__file__).resolve().parents[1]
    try:
        base = subprocess.run(
            ["git", "show", "c2f19f1c8:src/pmus_sports_two_sided.py"],
            cwd=root, capture_output=True, text=True, check=True).stdout
    except Exception:                                     # noqa: BLE001
        pytest.skip("git history unavailable")
    import difflib
    cur = Path(M.__file__).read_text().splitlines()
    removed = [l for l in difflib.unified_diff(base.splitlines(), cur,
                                               lineterm="", n=0)
               if l.startswith("-") and not l.startswith("---")]
    assert removed == []
