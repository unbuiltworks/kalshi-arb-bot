"""Audit of RC1's other log-only flags: PMUS_L5_HYBRID_SHADOW and
PMUS_SPORTS_WINWIN_CONTROLLER. No order, cancel or write path is reachable
from the hook; its only venue reads are the bounded public market-data reads
(spec, top_depth) queued under the separate RC4 flags; the controller is pure.

Static (AST, name-based call graph inside src/pmus_sports_two_sided.py) plus
behavioural checks. A name-based graph over-approximates calls by name, which
is the conservative direction for a "no order path" proof."""
import ast
import copy
import pathlib
import re
from decimal import Decimal as D

SRC = pathlib.Path("src/pmus_sports_two_sided.py")
ROOTS = ("_hybrid_shadow", "_hybrid_shadow_watched")
# background thread targets the hook can start (passed by reference)
THREAD_TARGETS = ("_rc4_resnap_loop", "_rc4_resnap_once", "_rc4_spec_once")
ORDER_WORDS = re.compile(r"(^|_)(place|cancel|submit|post|amend|replace_order"
                         r"|flatten|sell|buy|order_create|create_order)"
                         r"(_|$)", re.I)


def _graph():
    tree = ast.parse(SRC.read_text())
    funcs = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.ClassDef):
            for f in n.body:
                if isinstance(f, ast.FunctionDef):
                    funcs.setdefault(f.name, f)
    for f in tree.body:
        if isinstance(f, ast.FunctionDef):
            funcs.setdefault(f.name, f)
    return funcs


def _calls(f):
    out, venue = set(), set()
    for c in ast.walk(f):
        if isinstance(c, ast.Call):
            fn = c.func
            if isinstance(fn, ast.Attribute):
                out.add(fn.attr)
                v = fn.value
                if isinstance(v, ast.Attribute) and v.attr == "v" and \
                        isinstance(v.value, ast.Name) and v.value.id == "self":
                    venue.add(fn.attr)
            elif isinstance(fn, ast.Name):
                out.add(fn.id)
    return out, venue


def _reach(roots):
    funcs = _graph()
    seen, q, names, venue = set(), list(roots), set(), set()
    while q:
        x = q.pop()
        if x in seen or x not in funcs:
            continue
        seen.add(x)
        c, v = _calls(funcs[x])
        names |= c
        venue |= v
        q += [n for n in c if n in funcs]
    return seen, names, venue


def test_roots_exist():
    funcs = _graph()
    for r in ROOTS + THREAD_TARGETS:
        assert r in funcs, r


def test_no_order_or_cancel_name_is_reachable_from_the_hook():
    seen, names, venue = _reach(ROOTS + THREAD_TARGETS)
    bad = sorted(n for n in names | seen if ORDER_WORDS.search(n))
    assert bad == [], bad


def test_only_venue_reads_reachable_are_spec_and_top_depth():
    _, _, venue = _reach(ROOTS + THREAD_TARGETS)
    assert venue <= {"spec", "top_depth"}, venue
    _, _, venue_hook = _reach(ROOTS)
    # the hook itself never calls the venue; only the background thread does
    assert venue_hook == set(), venue_hook


def test_background_reads_are_gated_by_their_own_rc4_flags():
    src = SRC.read_text()
    for fn, flag in (("rc4_request_resnapshot", "RC4_RESNAPSHOT"),
                     ("rc4_request_spec", "RC4_FUNNEL_FIX")):
        i = src.index("    def %s(" % fn)
        body = src[i:src.index("\n    def ", i + 10)]
        assert "if not %s:\n            return False" % flag in body, fn


def test_spec_read_and_ledger_plan_value_only_under_reward_diagnostic():
    src = SRC.read_text()
    i = src.index("    def _hybrid_shadow(")
    body = src[i:src.index("\n    def ", i + 10)]
    j = body.index('os.environ.get("PMUS_L5_HYBRID_REWARD_DIAGNOSTIC") == "1"')
    k = body.index("t1 = time.perf_counter()")
    for call in ("rc4_request_spec", "reward_ledger_plan_value"):
        pos = [m.start() for m in re.finditer(call, body)]
        assert pos and all(j < p < k for p in pos), call


def test_winwin_controller_is_called_only_inside_the_hook_and_only_logged():
    src = SRC.read_text()
    assert src.count("WC.decide(") == 1
    assert src.count('"PMUS_SPORTS_WINWIN_CONTROLLER") == "1"') == 1
    i = src.index("    def _hybrid_shadow(")
    body = src[i:src.index("\n    def ", i + 10)]
    assert "WC.decide(" in body
    assert 'rec["winwin_controller"] = WC.decide(' in body
    # the record goes to log() and nowhere else
    uses = re.findall(r"\brec\b[^\n]*", body)
    assert "log(HS.KIND, **rec)" in body
    assert not any(re.search(r"(self|mk)\.?\[?.*=\s*rec\b", u) for u in uses)


def test_hook_call_sites_are_all_flag_gated_and_unbound():
    src = SRC.read_text()
    for m in re.finditer(r"_hybrid_shadow(_watched)?\(self[,)]|"
                         r"self\._hybrid_shadow(_watched)?\(", src):
        line_start = src.rfind("\n", 0, m.start()) + 1
        line = src[line_start:src.find("\n", m.start())]
        assert "=" not in line.split("_hybrid_shadow")[0], line
    gates = re.findall(r"if L5_HYBRID_SHADOW[^\n]*:\n\s+self\._hybrid_shadow",
                       src)
    assert len(gates) == 4, gates


def test_controller_and_hybrid_modules_import_no_io():
    allowed = {"__future__", "itertools", "os", "decimal", "typing", "time",
               "bisect", "datetime", "src"}
    allowed_src = {"pmus_l5_payoff", "pmus_fill_markout", "pmus_fees"}
    for f in ("src/l5_sports_winwin_controller.py", "src/l5_hybrid_shadow.py",
              "src/pmus_l5_payoff.py", "src/pmus_fill_markout.py",
              "src/pmus_fees.py"):
        for n in ast.walk(ast.parse(pathlib.Path(f).read_text())):
            if isinstance(n, ast.Import):
                assert {a.name.split(".")[0] for a in n.names} <= allowed, f
            elif isinstance(n, ast.ImportFrom):
                assert n.module.split(".")[0] in allowed, (f, n.module)
                if n.module == "src":
                    assert {a.name for a in n.names} <= allowed_src, f


def test_controller_flag_exact_and_off_by_default():
    from src import l5_sports_winwin_controller as WC
    assert WC.FLAG == "PMUS_SPORTS_WINWIN_CONTROLLER"
    src = SRC.read_text()
    assert 'os.environ.get("PMUS_SPORTS_WINWIN_CONTROLLER") == "1"' in src


def test_controller_decide_is_pure():
    from src import l5_sports_winwin_controller as WC
    pos = {"YES": D("5"), "NO": D("0")}
    cost = {"YES": D("2.40"), "NO": D("0")}
    pend = [{"side": "NO", "px": D("0.46"), "qty": D("5")}]
    args = copy.deepcopy((pos, cost, pend))
    out = WC.decide(pos, cost, outstanding=pend, book=None, fair=None,
                    semantics="binary", clip=1, cfg=WC.config({}))
    assert (pos, cost, pend) == args
    assert isinstance(out, dict)
