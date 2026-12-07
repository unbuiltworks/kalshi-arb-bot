"""L5 hybrid shadow: hand-computed decisions, triggers, rare events, latency
and the no-order-path proof (src/l5_hybrid_shadow.py + the sports hook)."""
import ast
import inspect
import statistics
import textwrap
import time
import types
from decimal import Decimal as D
from pathlib import Path

import pytest

from src import l5_hybrid_shadow as HS
from src import pmus_l5_payoff as PO

POS = {"YES": D(10), "NO": D(0)}
COST = {"YES": D("6.00"), "NO": D(0)}
# YES 0.65 x10 / 0.67 x10  ->  NO ask 0.35 x10, NO bid 0.33 x10
BOOK = HS.book_from_yes([("0.65", 10)], [("0.67", 10)])


def alt(rec, name):
    return next(a for a in rec["alternatives"] if a["alternative"] == name)


def test_hand_computed_lone_leg():
    r = HS.evaluate(POS, COST, book=BOOK)
    assert r["kind"] == "L5_HYBRID_SHADOW" and r["shadow_only"]
    assert r["deficit_side"] == "NO" and r["floor_now"] == D("-6.00")
    # max taker completion for floor >= 0: 0.38 (fee 0.16 -> +0.04);
    # 0.39 fails (fee 0.17 -> -0.07)
    assert r["max_completion_price_taker"] == D("0.38")
    t = alt(r, "TAKER_COMPLETE")
    # 10 @ 0.35: fee ceil-free banker's 0.0695*10*.35*.65=0.158 -> 0.16
    assert t["fee_gross_full"] == D("0.16")
    assert t["floor_full"] == D("0.34")             # 10 - 6 - 3.5 - .16
    assert t["worst_case_settlement"] == D("-6.00")  # 0 fill never excluded
    assert t["worst_one_leg"] == D("-6.00")
    assert t["executable_depth"] == D(10) and t["fill_prob"] == 1
    assert t["ev_net"] == D("0.34")
    h = alt(r, "HOLD")
    # mid 0.66: 0.66*4 + 0.34*(-6) = 0.60
    assert h["ev_net"] == D("0.60")
    m = alt(r, "MAKER_COMPLETE")
    # joins NO bid 0.33 (< maker max 0.40, < NO ask - tick 0.34)
    assert m["price"] == D("0.33") and m["fee_gross_full"] == 0
    assert m["floor_full"] == D("0.70")
    assert m["adverse_selection"] == D("0.10")      # 0.01 x 10 maker
    # 0.3*(0.70-0.10) + 0.7*0.60 = 0.60
    assert m["ev_net"] == D("0.60")
    assert m["partial_fill_qty"] == [D("2.50"), D("5.00")]
    # score = ev + 0.25 x expected floor: HOLD 0.60-1.50 = -0.90;
    # TAKER 0.34+0.085 = 0.425; MAKER 0.60+0.25*(0.21-4.20) = -0.3975
    assert h["score"] == D("-0.90") and t["score"] == D("0.425")
    assert m["score"] == D("-0.3975")
    assert r["chosen"] == "TAKER_COMPLETE"


def test_cheap_ask_taker_chosen():
    bk = HS.book_from_yes([("0.80", 10)], [("0.82", 10)])   # NO ask 0.20
    r = HS.evaluate(POS, COST, book=bk)
    t = alt(r, "TAKER_COMPLETE")
    # fee .0695*10*.2*.8=0.1112 -> 0.11; floor 10-6-2-0.11 = 1.89
    assert t["fee_gross_full"] == D("0.11") and t["floor_full"] == D("1.89")
    # HOLD ev 0.81*4 + 0.19*(-6) = 2.10 ; taker 1.89; maker: NO bid 0.18,
    # floor 2.20, ev 0.3*(2.20-0.10)+0.7*2.10 = 2.10
    assert alt(r, "HOLD")["ev_net"] == D("2.10")
    # TAKER 1.89+0.25*1.89 = 2.3625 beats HOLD 2.10-1.50 = 0.60
    assert r["chosen"] == "TAKER_COMPLETE"


def test_outstanding_order_worst_case_one_leg():
    pend = [{"side": "YES", "px": "0.60", "qty": "10", "action": "BUY"}]
    r = HS.evaluate(POS, COST, book=BOOK, pending=pend)
    h = alt(r, "HOLD")
    # pending YES fills alone: pos YES20 NO0 cost 12 -> floor -12
    assert h["worst_case_settlement"] == D("-12.00")
    t = alt(r, "TAKER_COMPLETE")
    # taker NO full + pending YES full: min(20,10) - 12 - 3.5 - .16
    assert t["worst_case_settlement"] == D("-12.00")
    assert t["worst_one_leg"] == D("-12.00")
    assert r["pending_orders"] == 1


def test_rewards_zero_unless_verified():
    r = HS.evaluate(POS, COST, book=BOOK, reward_rate="5")
    assert all(a["reward_marginal"] == 0 for a in r["alternatives"])
    r = HS.evaluate(POS, COST, book=BOOK, reward_rate="5",
                    reward_verified=True)
    assert alt(r, "MAKER_COMPLETE")["reward_marginal"] == D("1.5")


def test_learned_adverse_used_when_enough_fills():
    recs = [{"qty": "1", "h": {"30": {"markout": -0.03}}}] * 5
    adv = HS.learned_adverse(recs)
    assert adv == D("0.03")
    assert HS.learned_adverse(recs[:2]) is None
    r = HS.evaluate(POS, COST, book=BOOK, adverse_learned=adv)
    m = alt(r, "MAKER_COMPLETE")
    assert m["adverse_source"] == "learned_markout"
    assert m["adverse_selection"] == D("0.30")


def test_lock_and_grow_and_sell():
    pos, cost = {"YES": D(10), "NO": D(10)}, {"YES": D(4), "NO": D(5)}
    r = HS.evaluate(pos, cost, book=BOOK, grow_qty=5)
    assert r["locked"] and r["deficit_side"] is None
    g = alt(r, "GROW_LOCKED")
    # 5 NO @0.33 full: YES 10 vs cost 10.65 -> -0.65 (grow unhedged)
    assert g["worst_case_settlement"] == D("-0.65")
    assert alt(r, "HOLD")["worst_case_settlement"] == D(1)
    assert r["chosen"] != "GROW_LOCKED"          # would break the lock
    r2 = HS.evaluate(POS, COST, book=BOOK, sell_qty=10)
    s = alt(r2, "SELL")
    # sell YES 10 @0.65: fee .0695*10*.65*.35=.158->0.16; cost 6-6.5+.16
    assert s["floor_full"] == D("0.34")


# ---------------------------------------------------------- rare events
@pytest.mark.parametrize("book", [
    {},                                                    # halted / none
    HS.book_from_yes([], []),                              # empty
    HS.book_from_yes([("0.65", 10)], []),                  # one-sided
    HS.book_from_yes([], [("0.67", 10)]),
])
def test_degraded_books_never_raise_and_hold(book):
    r = HS.evaluate(POS, COST, book=book)
    assert r["alternatives"][0]["alternative"] == "HOLD"
    assert all(a["alternative"] != "TAKER_COMPLETE"
               or a["executable_depth"] > 0 for a in r["alternatives"])


def test_partial_fill_then_cancel_and_settled():
    # partial maker fill 4 of 10 NO then cancel: inventory + no pending
    r = HS.evaluate({"YES": 10, "NO": 4}, {"YES": "6", "NO": "1.40"},
                    book=BOOK)
    assert r["gap"] == D(6) and r["pending_orders"] == 0
    assert alt(r, "TAKER_COMPLETE")["qty"] == D(6)
    # balanced (settled / fully paired): nothing to complete
    r = HS.evaluate({"YES": 10, "NO": 10}, {"YES": 6, "NO": 3.5}, book=BOOK)
    assert [a["alternative"] for a in r["alternatives"]] == ["HOLD"]


def test_trigger_causes_and_debounce():
    tr = HS.Trigger({"min_interval_s": D(5), "forced_interval_s": D("0.5")})
    s = {"bid": "0.60", "ask": "0.62", "bid_qty": 10, "ask_qty": 10,
         "game_state": ("live", None), "reward": ("0.03", 50, True),
         "inv": ("10", "0")}
    assert tr.check("m", 0, s) == ["initial"]
    assert tr.check("m", 1, dict(s, bid="0.70", ask="0.72")) == []  # gap
    assert tr.suppressed == 1
    assert tr.check("m", 6, dict(s, bid="0.61", ask="0.63")) == ["price"]
    assert tr.check("m", 12, dict(s, bid="0.61", ask="0.63")) == []  # none
    s2 = dict(s, bid="0.61", ask="0.63")
    assert tr.check("m", 20, dict(s2, ask_qty=100)) == ["book"]
    s3 = dict(s2, ask_qty=100)
    assert tr.check("m", 30, dict(s3, game_state=("break", None))) == \
        ["game_state"]
    s4 = dict(s3, game_state=("break", None))
    assert tr.check("m", 40, dict(s4, reward=None)) == ["reward"]  # ends
    s5 = dict(s4, reward=None)
    assert tr.check("m", 40.2, dict(s5, inv=("10", "4")),
                    forced="fill") == []                 # forced gap 0.5
    assert tr.check("m", 41, dict(s5, inv=("10", "4")),
                    forced="fill") == ["fill", "inventory"]
    # reconnect: book disappears then returns -> price cause
    assert tr.check("m", 50, dict(s5, inv=("10", "4"), bid=None,
                                  ask=None)) == ["price"]


def test_btc5m_flag_default_off():
    assert HS.btc5m_completion_shadow(POS, COST, book=BOOK, env={}) is None
    r = HS.btc5m_completion_shadow(
        POS, COST, book=BOOK, env={"PMUS_L5_HYBRID_SHADOW_BTC5M": "1"})
    assert r["lane"] == "crypto" and r["max_completion_price_taker"] == \
        D("0.38")
    assert HS.sports_on({}) is False


def test_latency_budget():
    pend = [{"side": "YES", "px": "0.60", "qty": "10"}] * 3
    xs = []
    for _ in range(200):
        t0 = time.perf_counter()
        HS.evaluate(POS, COST, book=BOOK, pending=pend, grow_qty=5)
        xs.append((time.perf_counter() - t0) * 1000)
    xs.sort()
    p50, p99 = xs[100], xs[197]
    print(f"\nL5_HYBRID eval latency ms p50={p50:.2f} p99={p99:.2f} "
          f"max={xs[-1]:.2f}")
    assert p99 < 100


# ------------------------------------------------------- no order path
FORBIDDEN = {"place", "_vcancel", "cancel", "cancel_all_own",
             "_cancel_all_own", "status", "gget", "post", "delete", "put",
             "request", "save", "bbo", "top_depth", "_exact_read",
             "_record_fill", "batch", "latch"}


def _calls(tree):
    for n in ast.walk(tree):
        if isinstance(n, ast.Call):
            f = n.func
            yield f.attr if isinstance(f, ast.Attribute) else getattr(
                f, "id", None)


def test_shadow_module_has_no_order_path():
    src = Path(HS.__file__).read_text()
    tree = ast.parse(src)
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mods.add(n.module or "")
            mods |= {f"{n.module}.{a.name}" for a in n.names}
    allowed = {"__future__", "os", "time", "decimal", "typing", "src",
               "src.pmus_l5_payoff", "src.pmus_fill_markout",
               "decimal.Decimal", "typing.Any", "typing.Dict",
               "typing.Iterable", "typing.List", "typing.Mapping",
               "typing.Optional", "__future__.annotations"}
    assert mods <= allowed, mods - allowed
    assert not (set(_calls(tree)) & FORBIDDEN)


def test_sports_hook_has_no_order_path_ast_and_runtime():
    from src import pmus_sports_two_sided as M
    fn = M.Engine._hybrid_shadow
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    assert not (set(_calls(tree)) & FORBIDDEN)

    class Boom:
        states = {}                                  # memory, not a call

        def __getattr__(self, k):
            raise AssertionError(f"venue touched: {k}")

    logged = []
    orig = M.log
    M.log = lambda kind, **kw: logged.append((kind, kw))
    try:
        eng = types.SimpleNamespace(v=Boom(), b=Boom())
        eng.place = eng._vcancel = Boom().__getattr__
        mk = {"pos": {"YES": "10", "NO": "0"},
              "cost": {"YES": "6.00", "NO": "0"},
              "orders": {"o1": {"side": "YES", "px": "0.60", "qty": "10",
                                "filled": "4", "open": True}}}
        before = repr(mk)
        fn(eng, "m", mk, forced="fill",
           bbo={"bid": D("0.65"), "ask": D("0.67")})
        assert repr(mk) == before                    # engine state intact
    finally:
        M.log = orig
    kinds = [k for k, _ in logged]
    assert kinds == ["L5_HYBRID_SHADOW"], logged
    kw = logged[0][1]
    assert kw["cause"][0] == "fill" and kw["pending_orders"] == 1
    assert kw["eval_ms"] >= 0


def test_sports_flag_default_off():
    from src import pmus_sports_two_sided as M
    assert M.L5_HYBRID_SHADOW is False


# ------------------------------------- flat market: entries are evaluated
FLAT = {"YES": D(0), "NO": D(0)}


def test_flat_market_considers_open_pair_and_grow_with_reasons():
    bk = HS.book_from_yes([("0.49", 10)], [("0.50", 10)])
    r = HS.evaluate(FLAT, FLAT, book=bk, grow_qty=1)
    names = {a["alternative"]: a for a in r["alternatives"]}
    assert {"OPEN_PAIR", "ENTER_YES", "ENTER_NO"} <= set(names)
    for a in r["alternatives"]:
        assert a["considered"] is True and "admissible" in a
        assert "rejection" in a
        for k in ("ev_net", "worst_case_settlement", "fee_gross_full",
                  "adverse_selection", "reward_marginal"):
            assert k in a
    skipped = {s["alternative"]: s["rejection"] for s in r["not_considered"]}
    assert skipped["MAKER_COMPLETE"] == "not_applicable:no_deficit"
    assert skipped["SELL"] == "not_applicable:no_deficit"
    assert skipped["GROW"] == "not_applicable:flat"
    assert r["missing_inputs"] == []


def test_open_pair_chosen_hand_computed():
    # YES 0.30/0.70 -> NO bid 0.30; mid 0.50, fill p 0.3 each, adverse .01
    bk = HS.book_from_yes([("0.30", 10)], [("0.70", 10)])
    r = HS.evaluate(FLAT, FLAT, book=bk, grow_qty=1)
    op = next(a for a in r["alternatives"] if a["alternative"] == "OPEN_PAIR")
    # both  p=.09: pnl .40 - adv .02 = .38, floor .40
    # one leg p=.21 each: ev .5*.7-.5*.3-.01 = .19, floor -.30
    # ev = .09*.38 + .42*.19 = .114 ; E[floor] = .036 - .126 = -.09
    assert op["price"] == {"YES": D("0.30"), "NO": D("0.30")}
    assert op["ev_net"] == D("0.114") and op["expected_floor"] == D("-0.09")
    assert op["score"] == D("0.0915")
    assert op["worst_case_settlement"] == D("-0.30")
    assert op["floor_full"] == D("0.40") and op["admissible"]
    g = next(a for a in r["alternatives"]
             if a["alternative"] == "ENTER_YES")
    # single bid .30: ev .3*(.2-.01) = .057; score .057-.25*.09 = .0345
    assert g["ev_net"] == D("0.057") and g["score"] == D("0.0345")
    assert r["chosen"] == "OPEN_PAIR"


def test_hold_correct_when_bids_plus_adverse_exceed_one():
    # YES 0.49/0.50 -> NO bid 0.50: 0.99 + 2 x .01 adverse > 1
    bk = HS.book_from_yes([("0.49", 10)], [("0.50", 10)])
    # default pair cap 0.98 lowers NO to 0.49: ev exactly 0 = HOLD -> no
    r = HS.evaluate(FLAT, FLAT, book=bk, grow_qty=1)
    op = next(a for a in r["alternatives"] if a["alternative"] == "OPEN_PAIR")
    assert op["ev_net"] == 0 and op["rejection"] == "ev_negative"
    assert r["chosen"] == "HOLD"
    r = HS.evaluate(FLAT, FLAT, book=bk, grow_qty=1, pair_cap="1")
    op = next(a for a in r["alternatives"] if a["alternative"] == "OPEN_PAIR")
    # mid .495; both .09*(.01-.02)*(.01-.02) + one-leg .21*(.005-.01) + .21*(.005-.01)
    assert op["ev_net"] == D("-0.0030")
    assert op["admissible"] is False and op["rejection"] == "ev_negative"
    assert r["chosen"] == "HOLD"


def test_open_pair_respects_pair_cap_and_missing_inputs_logged():
    bk = HS.book_from_yes([("0.49", 10)], [("0.50", 10)])
    r = HS.evaluate(FLAT, FLAT, book=bk, grow_qty=1, pair_cap="0.95")
    op = next(a for a in r["alternatives"] if a["alternative"] == "OPEN_PAIR")
    assert op["price"] == {"YES": D("0.49"), "NO": D("0.46")}
    assert op["pair_price"] <= D("0.95")
    r = HS.evaluate(FLAT, FLAT, book={})
    assert set(r["missing_inputs"]) == {"book", "fair"}
    sk = {s["alternative"]: s["rejection"] for s in r["not_considered"]}
    assert sk["GROW"] == "not_applicable:flat"
    assert sk["OPEN_PAIR"] == sk["ENTER_YES"] == "no_book"
    r = HS.evaluate(FLAT, FLAT, book=bk)
    sk = {s["alternative"]: s["rejection"] for s in r["not_considered"]}
    assert sk["ENTER_NO"] == sk["OPEN_PAIR"] == "missing_input:base_qty"
    assert r["chosen"] == "HOLD" and all(r["hold_why"].values())
    assert r["chosen"] == "HOLD"


def test_replay_seeds_inventory_and_counts_markets():
    from src import l5_hybrid_tape_replay as RP
    recs = [{"k": "ev", "kind": "heartbeat", "t": 0,
             "markets": {"m1": {"pos": {"YES": "2", "NO": "0"},
                                "cost": {"YES": "1.00", "NO": "0"}}}},
            {"k": "book", "t": 1, "slug": "m1", "bids": [["0.40", 5]],
             "asks": [["0.45", 5]]},
            {"k": "book", "t": 1, "slug": "m2", "bids": [["0.40", 5]],
             "asks": [["0.45", 5]]}]
    out = RP.replay(recs)
    assert out["seeded_inventory"] == {"m1": {"YES": "2", "NO": "0"}}
    assert out["markets_seen"] == 2
    assert out["markets_with_nonzero_position"] == 1
    assert out["decisions"][0]["deficit_side"] == "NO"


# ------------------------- end to end through Engine._hybrid_shadow (live)
from tests.test_pmus_sports_final_gate import g  # noqa: E402,F401

SLUG = "aec-atp-a-b-2026-11-25"


class _FakeWs:
    """The socket's memory as the live hook reads it."""

    def __init__(self, depth, bbo=None):
        self.d, self.b = depth, bbo or {}

    def fresh_depth(self, slug):
        return self.d.get(slug)

    def fresh_bbo(self, slug):
        return self.b.get(slug)


def _shadow(e, v, monkeypatch, bid, ask, dq=(100, 100), forced=None,
            decision=None):
    from src import pmus_sports_two_sided as M
    got = []
    monkeypatch.setattr(M, "log", lambda k, **kw: got.append((k, kw)))
    v.__dict__["ws"] = _FakeWs({SLUG: {"bid_qty": D(dq[0]),
                                       "ask_qty": D(dq[1]),
                                       "source": "ws"}})
    e.__dict__.pop("_hs_trig", None)
    e._hybrid_shadow(SLUG, e.b.m(SLUG), forced=forced,
                     bbo={"bid": D(bid), "ask": D(ask)}, decision=decision)
    recs = [kw for k, kw in got if k == "L5_HYBRID_SHADOW"]
    assert recs, got
    return recs[-1]


def _names(r):
    return {a["alternative"]: a for a in r["alternatives"]}


def _hold_ok(r):
    if r["chosen"] == "HOLD":
        assert r["hold_why"] and all(r["hold_why"].values())


def test_e2e_empty_inventory(g, monkeypatch):
    e, v = g
    r = _shadow(e, v, monkeypatch, "0.30", "0.70")
    n = _names(r)
    assert {"HOLD", "ENTER_YES", "ENTER_NO", "OPEN_PAIR"} <= set(n)
    assert r["sizing"]["base_qty"] == D("1")
    assert {c["name"] for c in r["sizing"]["caps"]} >= {
        "order_clip", "per_market_spend", "per_market_unpaired",
        "campaign_unpaired"}
    assert n["OPEN_PAIR"]["qty"] == 1 and n["OPEN_PAIR"]["admissible"]
    assert r["chosen"] == "OPEN_PAIR" and r["missing_inputs"] == []
    sk = {x["alternative"]: x["rejection"] for x in r["not_considered"]}
    assert sk["MAKER_COMPLETE"] == "not_applicable:no_deficit"


def test_e2e_hold_when_pair_too_expensive(g, monkeypatch):
    e, v = g
    r = _shadow(e, v, monkeypatch, "0.49", "0.50")
    assert r["chosen"] == "HOLD"
    _hold_ok(r)
    assert r["hold_why"]["OPEN_PAIR"] in ("ev_negative", "score_not_higher")


def test_e2e_asymmetric_inventory_pair_cap_binds(g, monkeypatch):
    e, v = g
    mk = e.b.m(SLUG)
    mk["pos"]["YES"], mk["cost"]["YES"] = D("2"), D("1.00")   # avg 0.50
    r = _shadow(e, v, monkeypatch, "0.48", "0.50")
    n = _names(r)
    assert r["deficit_side"] == "NO" and r["gap"] == D("2")
    assert "MAKER_COMPLETE" in n and "SELL" in n
    # NO bid 0.50 + avg 0.50 > the engine's pair cap -> cap - 0.50
    assert n["ENTER_NO"]["price"] == n["ENTER_NO"]["pair_cap"] - D("0.50")
    assert n["ENTER_NO"]["price"] < D("0.50")
    assert n["ENTER_NO"]["price_bound_by"]["NO"] == "pair_cap"
    # ENTER_YES adds to the heavy side: the unpaired caps bind
    assert "ENTER_YES" in n or any(
        x["alternative"] == "ENTER_YES" for x in r["not_considered"])
    _hold_ok(r)


def test_e2e_unpaired_cap_binds_size(g, monkeypatch):
    from src import pmus_rn1_replica as R
    monkeypatch.setattr(R, "QTY", D("5"))
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("0.70"))
    e, v = g
    r = _shadow(e, v, monkeypatch, "0.30", "0.70")
    n = _names(r)
    # one leg at 0.30: 0.70 / 0.30 -> 2 contracts
    assert n["ENTER_YES"]["qty"] == 2
    assert n["ENTER_YES"]["size_bound_by"] == "per_market_unpaired"


def test_e2e_partial_fill_pending(g, monkeypatch):
    e, v = g
    mk = e.b.m(SLUG)
    mk["pos"]["YES"], mk["cost"]["YES"] = D("2"), D("0.90")
    mk["pos"]["NO"], mk["cost"]["NO"] = D("1"), D("0.45")
    mk["orders"]["o1"] = {"side": "NO", "px": "0.45", "qty": "2",
                          "filled": "1", "open": True}
    r = _shadow(e, v, monkeypatch, "0.50", "0.55", forced="fill")
    assert r["cause"][0] == "fill" and r["pending_orders"] == 1
    n = _names(r)
    # the pending NO fill closes the gap: HOLD's worst includes it
    assert n["HOLD"]["worst_case_settlement"] == D("-0.35")
    _hold_ok(r)


def test_e2e_replenish_after_fill(g, monkeypatch):
    e, v = g
    mk = e.b.m(SLUG)
    mk["pos"]["YES"], mk["cost"]["YES"] = D("1"), D("0.30")
    mk["pos"]["NO"], mk["cost"]["NO"] = D("1"), D("0.30")
    r = _shadow(e, v, monkeypatch, "0.30", "0.70", forced="fill")
    assert r["locked"] and r["floor_now"] == D("0.40")
    n = _names(r)
    assert "OPEN_PAIR" in n and "GROW_LOCKED" in n
    cap = next(c for c in r["sizing"]["caps"]
               if c["name"] == "per_market_spend")
    assert cap["room"] == "7.40"                       # 8 - 0.60
    assert r["chosen"] == "OPEN_PAIR"


def test_e2e_lock_and_grow(g, monkeypatch):
    e, v = g
    mk = e.b.m(SLUG)
    mk["pos"]["YES"], mk["cost"]["YES"] = D("5"), D("2.00")
    mk["pos"]["NO"], mk["cost"]["NO"] = D("5"), D("2.00")
    r = _shadow(e, v, monkeypatch, "0.40", "0.45")
    n = _names(r)
    assert r["locked"] and "GROW_LOCKED" in n
    assert n["GROW_LOCKED"]["considered"]
    assert n["GROW_LOCKED"]["admissible"] or n["GROW_LOCKED"]["rejection"]
    _hold_ok(r)


def test_e2e_missing_bbo_named(g, monkeypatch):
    from src import pmus_sports_two_sided as M
    e, v = g
    got = []
    monkeypatch.setattr(M, "log", lambda k, **kw: got.append((k, kw)))
    e._hybrid_shadow(SLUG, e.b.m(SLUG), bbo=None)
    r = [kw for k, kw in got if k == "L5_HYBRID_SHADOW"][-1]
    assert "bbo" in r["missing_inputs"] and r["chosen"] == "HOLD"
    _hold_ok(r)


def test_replay_uses_the_live_input_path(monkeypatch):
    from src import l5_hybrid_tape_replay as RP
    seen = []
    orig = HS.evaluate_market
    monkeypatch.setattr(HS, "evaluate_market",
                        lambda *a, **k: seen.append(k) or orig(*a, **k))
    out = RP.replay([{"k": "book", "t": 1, "slug": "m", "bids": [["0.30", 5]],
                      "asks": [["0.70", 5]]}])
    assert seen and seen[0]["bbo"] == {"bid": D("0.30"), "ask": D("0.70")}
    live = orig(FLAT, FLAT, bbo=seen[0]["bbo"], depth=seen[0]["depth"],
                orders={}, sizing={"base_qty": D(1), "caps": []},
                cause=["initial"], slug="m")
    assert out["decisions"][0]["chosen"] == live["chosen"] == "OPEN_PAIR"


def test_e2e_depth_sources_and_reward_state(g, monkeypatch):
    import time as _t
    from src import pmus_sports_two_sided as M
    e, v = g
    r = _shadow(e, v, monkeypatch, "0.30", "0.70")
    assert r["context"]["depth_source"] == "ws"
    n = _names(r)
    assert n["ENTER_YES"]["executable_depth"] == {"YES": D(100)}
    # no socket depth: the public-book cache, else missing_input:depth
    v.__dict__["ws"] = None
    v.__dict__["_depth"] = {SLUG: (_t.monotonic(), {"bid_qty": D(7),
                                                    "ask_qty": D(9)})}
    got = []
    monkeypatch.setattr(M, "log", lambda k, **kw: got.append((k, kw)))
    e.__dict__.pop("_hs_trig", None)
    e._hybrid_shadow(SLUG, e.b.m(SLUG),
                     bbo={"bid": D("0.30"), "ask": D("0.70")})
    r = got[-1][1]
    assert r["context"]["depth_source"] == "public_book_cache"
    v.__dict__["_depth"] = {}
    e.__dict__.pop("_hs_trig", None)
    e._hybrid_shadow(SLUG, e.b.m(SLUG),
                     bbo={"bid": D("0.30"), "ask": D("0.70")})
    assert "depth" in got[-1][1]["missing_inputs"]
    # reward: discovery not run / no programme / programme / off
    monkeypatch.setattr(M, "rewards_on", lambda: True)
    assert M.Engine._hybrid_reward_state({}) == "missing_input:reward"
    assert M.Engine._hybrid_reward_state({"reward": None}) == "no_programme"
    assert M.Engine._hybrid_reward_state({"reward": {"maxSpread": 3}}) == \
        "programme"
    monkeypatch.setattr(M, "rewards_on", lambda: False)
    assert M.Engine._hybrid_reward_state({}) == "rewards_off"


def test_ws_records_top_quantities():
    from src import pmus_two_sided_ws as W
    t = [100.0]
    ws = W.TwoSidedWs(clock=lambda: t[0], log=lambda *a, **k: None)
    ws.ingest({"marketSlug": "m", "bids": [{"px": "0.40", "qty": "12"}],
               "offers": [{"px": "0.45", "qty": "30"}]})
    assert ws.fresh_depth("m") == {"bid_qty": D("12"), "ask_qty": D("30"),
                                   "source": "ws"}
    t[0] += 11
    assert ws.fresh_depth("m") is None


def test_e2e_watched_candidates_logged_without_book_entry(g, monkeypatch):
    from src import pmus_sports_two_sided as M
    e, v = g
    monkeypatch.setattr(M, "L5_HYBRID_SHADOW", True)
    e._rot_watch = ["aec-cand-1"]
    e._rank_watch = ["aec-cand-2", "aec-cand-1"]
    v.__dict__["ws"] = _FakeWs(
        {"aec-cand-1": {"bid_qty": D(50), "ask_qty": D(50), "source": "ws"}},
        {"aec-cand-1": {"bid": D("0.30"), "ask": D("0.70")}})
    got = []
    monkeypatch.setattr(M, "log", lambda k, **kw: got.append((k, kw)))
    e._hybrid_shadow_watched()
    recs = {kw["slug"]: kw for k, kw in got if k == "L5_HYBRID_SHADOW"}
    assert set(recs) == {"aec-cand-1", "aec-cand-2"}
    assert recs["aec-cand-1"]["context"]["watched"] is True
    assert recs["aec-cand-1"]["chosen"] == "OPEN_PAIR"
    assert "bbo" in recs["aec-cand-2"]["missing_inputs"]
    assert "aec-cand-1" not in e.b.d["markets"]          # no book entry
    got.clear()
    e._hybrid_shadow_watched()                           # debounced
    assert not [k for k, _ in got if k == "L5_HYBRID_SHADOW"]
