"""Category unpaired caps + adaptive inventory (offline, default OFF). #251"""
import ast
import json
import pathlib
from decimal import Decimal as D

from src import l5_sports_unpaired_caps as U
from src import l5_sports_winwin_controller as WC

ON = {U.FLAG_CAPS: "1"}
ADAPT = {U.FLAG_CAPS: "1", U.FLAG_ADAPTIVE: "1"}


def pol(env=ON):
    return U.policy_from_env(env)


def test_default_off_returns_none():
    assert U.policy_from_env({}) is None
    assert U.policy_from_env({U.FLAG_ADAPTIVE: "1"}) is None
    assert U.policy_from_env({U.FLAG_CAPS: "0"}) is None


def test_cap_lookup_sport_then_category_then_default():
    p = pol()
    assert p.base_cap("cfb")[:2] == (D(0), D(0))
    assert p.base_cap("atp")[:2] == (D(5), D("2.5"))       # tennis category
    assert p.base_cap("nba")[:2] == (D(10), D(5))           # default
    assert U.category_of("setkameua") == "table_tennis"
    assert U.sport_of("aec-cfb-utsa-uab-2026-11-21") == "cfb"


def test_loss_tail_sport_allows_completion_only():
    p = pol()
    pos, cost = {"YES": D(5), "NO": D(0)}, {"YES": D("2.5"), "NO": D(0)}
    assert p.allowed_add("cfb", pos, cost, "YES", "0.5", 3)[0] == 0
    # completion on the short side: always allowed up to equalising qty
    q, r = p.allowed_add("cfb", pos, cost, "NO", "0.45", 5)
    assert q == 5 and r == "unpaired:completion"
    # excess beyond equalising is new unpaired -> capped at 0
    assert p.allowed_add("cfb", pos, cost, "NO", "0.45", 8)[0] == 5
    # flat open in an excluded sport: refused
    assert p.allowed_add("cfb", {}, {}, "YES", "0.5", 2)[0] == 0


def test_qty_and_notional_caps():
    p = pol()
    pos, cost = {"YES": D(3), "NO": D(0)}, {"YES": D("1.5"), "NO": D(0)}
    q, r = p.allowed_add("atp", pos, cost, "YES", "0.5", 5)   # qty cap 5
    assert q == 2 and "cap[tennis]" in r
    p2 = U.UnpairedPolicy(caps=U.parse_caps('{"atp":{"qty":100,"usd":2}}'))
    q, _ = p2.allowed_add("atp", pos, cost, "YES", "0.5", 5)  # $0.5 room
    assert q == 1


def test_adaptive_shrinks_then_stops():
    p = pol(ADAPT)
    def a(u):
        pos, cost = {"YES": D(u), "NO": D(0)}, {"YES": D(u) * D("0.3"), "NO": D(0)}
        return p.allowed_add("nba", pos, cost, "YES", "0.3", 4)[0]
    assert a(0) == 4                # at 0% used: full
    assert a(5) < 4 and a(5) > 0    # 50% used: shrunk
    assert a(8) == 0                # 80% used: stop
    assert a(4) >= a(5) >= a(6)     # monotone in residual


def test_adaptive_tightens_on_realized_losses_only():
    p = pol(ADAPT)
    assert p.cap("atp")[0] == 5
    p.ledger.record_settled_residual("atp", "1.0")       # gain: ignored
    assert p.cap("atp")[0] == 5
    p.ledger.record_settled_residual("wta", "-2.1")      # category loss
    assert p.cap("atp")[0] == D("2.5")
    p.ledger.record_settled_residual("atp", "-2")        # total 4.1 -> 2 steps
    assert p.cap("atp")[0] == D("1.25")
    p.ledger.record_settled_residual("itfme", "-2")      # 6.1 -> 0.625 < 1
    assert p.cap("atp")[0] == 0
    assert p.cap("nba")[0] == 10                         # other category untouched
    assert pol(ON).cap("atp")[0] == 5                    # non-adaptive: no tighten


def test_bad_json_fails_closed_to_defaults():
    t = U.parse_caps("{not json")
    assert t["cfb"]["qty"] == 0 and t["default"]["qty"] == 10
    t = U.parse_caps(json.dumps({"atp": {"qty": -3, "usd": "x"}}))
    assert t["atp"]["qty"] == 10    # invalid -> default cap, never looser


def test_controller_unchanged_without_policy():
    pos, cost = {"YES": D(2), "NO": D(0)}, {"YES": D("1"), "NO": D(0)}
    cand = {"side": "YES", "px": "0.55", "qty": "1", "taker": False}
    a = WC.evaluate(pos, cost, cand)
    b = WC.evaluate(pos, cost, cand, unpaired_policy=None, sport="cfb")
    assert a == b and a["decision"] == "KEEP"


def test_controller_with_policy_caps_extend_keeps_complete():
    p = U.policy_from_env({U.FLAG_CAPS: "1",
                           U.ENV_JSON: '{"nba": {"qty": 2.5, "usd": 5}}'})
    pos, cost = {"YES": D(2), "NO": D(0)}, {"YES": D("1"), "NO": D(0)}
    ext = WC.evaluate(pos, cost, {"side": "YES", "px": "0.55", "qty": "1"},
                      unpaired_policy=p, sport="cfb")
    assert ext["decision"] == "REFUSE" and "unpaired:cap" in ext["reason"]
    cmp_ = WC.evaluate(pos, cost, {"side": "NO", "px": "0.40", "qty": "2"},
                       unpaired_policy=p, sport="cfb")
    assert cmp_["decision"] == "KEEP" and cmp_["role"] == "COMPLETE"
    shr = WC.evaluate(pos, cost, {"side": "YES", "px": "0.55", "qty": "1"},
                      unpaired_policy=p, sport="nba")
    assert shr["decision"] == "SHRINK" and D(shr["qty"]) == D("0.5")
    d = WC.decide(pos, cost, candidates=[
        {"side": "YES", "px": "0.55", "qty": "1"},
        {"side": "NO", "px": "0.40", "qty": "2"}], unpaired_policy=p, sport="cfb")
    assert d["action"] == "BUY" and d["chosen"]["side"] == "NO"


def test_module_imports_stdlib_only():
    tree = ast.parse(pathlib.Path(U.__file__).read_text())
    mods = {n.module if isinstance(n, ast.ImportFrom) else a.name
            for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
            for a in (n.names if isinstance(n, ast.Import) else [None])}
    assert mods <= {"__future__", "json", "os", "dataclasses", "decimal", "typing"}
