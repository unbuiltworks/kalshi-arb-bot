"""PMUS_RN1_MKT_SHADOW: verified spread / total markets are priced and the
would-quote is logged -- with NO order path. The shadow is built from read
callables only; these tests prove it cannot reach a placement call."""
import ast
import copy
import inspect
import json
import pathlib
from datetime import datetime
from decimal import Decimal as D

import pytest

from src import pmus_market_hooks as MH
from src import pmus_market_shadow as MSH
from src import pmus_sports_two_sided as M
from tests.test_pmus_enabled_mode_safety import _engine

FX = json.loads((pathlib.Path(__file__).parent / "fixtures" /
                 "market_types_20261129.json").read_text())
EV = "nba-lal-mem-2026-11-29"
ML = "aec-" + EV
START = datetime.fromisoformat(
    FX[EV]["us"][0]["gameStartTime"].replace("Z", "+00:00")).timestamp()


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def build(monkeypatch, kinds=("spread", "total"), intl=(0.50, 0.52),
          us=(0.47, 0.49)):
    for k in ("PMUS_RN1_MKT_FAMILIES", "PMUS_RN1_MKT_REFUSE",
              "PMUS_RN1_MKT_PERIODS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(MH, "_SIBLING", {})
    clock = Clock(START - 1800)
    fx = copy.deepcopy(FX[EV])
    seen, logs = [], []
    book = {"us": us, "intl": intl}

    def pm_get(path):
        seen.append(("pm", path))
        if path.startswith("/v1/events?"):
            return {"events": [{"slug": EV, "startTime": fx["us"][0][
                "gameStartTime"], "markets": [
                    {"slug": ML, "gameStartTime": fx["us"][0][
                        "gameStartTime"]}]}]}
        if path.startswith("/v1/events/slug/"):
            return {"event": {"slug": EV, "markets": fx["us"]}}
        if path.startswith("/v1/markets/") and path.endswith("/book"):
            b, a = book["us"]
            return {"marketData": {"state": "MARKET_STATE_OPEN",
                    "bids": [{"px": {"value": str(b)}, "qty": "300"},
                             {"px": {"value": str(b - 0.01)}, "qty": "500"}],
                    "offers": [{"px": {"value": str(a)}, "qty": "200"}]}}
        raise AssertionError("unexpected US path " + path)

    def gamma_get(path):
        seen.append(("gamma", path))
        return fx["intl"]

    def clob(path):
        seen.append(("clob", path))
        b, a = book["intl"]
        return {"bids": [{"price": str(b), "size": "900"}],
                "asks": [{"price": str(a), "size": "800"}]}
    sh = MSH.MarketShadow(pm_get, gamma_get, clob, kinds=kinds,
                          log=lambda kind, **kw: logs.append((kind, kw)),
                          clock=clock)
    return sh, clock, seen, logs, book


def rows(logs, kind="MKT_SHADOW"):
    return [kw for k, kw in logs if k == kind]


# ------------------------------------------------------------ off / config
def test_default_off_constructs_nothing(monkeypatch, tmp_path):
    monkeypatch.delenv("PMUS_RN1_MKT_SHADOW", raising=False)
    assert MSH.shadow_kinds() == ()
    assert MSH.start(lambda p: 1 / 0) is None
    e, _v = _engine(tmp_path, monkeypatch)
    assert e.mkt_shadow is None


def test_unknown_word_or_moneyline_fails_closed(monkeypatch):
    logs = []
    for raw in ("spreads", "moneyline", "spread,prop"):
        monkeypatch.setenv("PMUS_RN1_MKT_SHADOW", raw)
        assert MSH.shadow_kinds() == ()
        assert MSH.start(lambda p: 1 / 0,
                         lambda k, **kw: logs.append(k)) is None
    assert logs == ["market_shadow_config_error"] * 3
    assert MSH.shadow_kinds("total,spread,total") == ("total", "spread")


# ------------------------------------------------------- no order path
def test_shadow_module_has_no_placement_call_and_no_engine_import():
    src = inspect.getsource(MSH)
    tree = ast.parse(src)
    imported = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            imported |= {"%s.%s" % (n.module, a.name) for a in n.names}
        elif isinstance(n, ast.Import):
            imported |= {a.name for a in n.names}
    allowed_src = {"src.pmus_market_hooks", "src.pmus_market_types",
                   "src.pmus_sports_xv"}
    assert {i for i in imported if i.startswith("src.")} <= allowed_src
    called = {n.func.attr for n in ast.walk(tree)
              if isinstance(n, ast.Call) and isinstance(n.func,
                                                        ast.Attribute)}
    forbidden = {"place", "cancel", "cancel_all", "submit", "post",
                 "place_order", "final_gate", "step_market", "select"}
    assert not (called & forbidden)
    # and the modules it builds on have none either
    for mod in (MH, __import__("src.pmus_market_types",
                               fromlist=["x"])):
        t = ast.parse(inspect.getsource(mod))
        c = {n.func.attr for n in ast.walk(t) if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Attribute)}
        assert not (c & forbidden)


def test_engine_hands_the_shadow_the_public_get_only(monkeypatch, tmp_path):
    """Built through the real Engine: the shadow holds no venue, engine or
    book, and a venue whose order methods raise is never touched."""
    monkeypatch.setenv("PMUS_RN1_MKT_SHADOW", "spread,total")
    started = []
    monkeypatch.setattr(MSH.MarketShadow, "start",
                        lambda self: started.append(self))
    from tests.test_pmus_sports_two_sided import FakeVenue
    v = FakeVenue()
    v.states = {}
    v.gget = lambda p: {}

    def boom(*a, **k):
        raise AssertionError("the shadow reached an order call")
    v.place = v.cancel = boom
    e = M.Engine(v, M.Book(tmp_path / "s.json"))
    sh = e.mkt_shadow
    assert started == [sh] and sh.kinds == ("spread", "total")
    held = list(vars(sh).values()) + list(vars(sh.verifier).values())
    assert not any(x is v or x is e or x is e.b for x in held)
    assert not any(isinstance(x, (M.Engine, M.Book, FakeVenue))
                   for x in held)
    assert sh.status()["places_orders"] is False
    assert e.mkt is None                 # trading path: moneyline only


def test_a_full_tick_makes_only_public_reads(monkeypatch):
    sh, clock, seen, logs, _b = build(monkeypatch)
    sh.tick(sleep=lambda s: None)
    clock.t += 20
    sh.tick(sleep=lambda s: None)
    assert seen and all(
        (who == "pm" and (p.startswith("/v1/events?") or
                          p.startswith("/v1/events/slug/") or
                          (p.startswith("/v1/markets/") and
                           p.endswith("/book"))))
        or (who == "gamma" and p.startswith("/events?slug="))
        or (who == "clob" and p.startswith("/book?token_id="))
        for who, p in seen)
    assert MH._SIBLING == {}             # nothing registered with the engine


# ------------------------------------------------------------ what it logs
def test_rows_carry_fair_edge_would_price_touch_and_queue(monkeypatch):
    sh, clock, _seen, logs, _b = build(monkeypatch)
    sh.tick(sleep=lambda s: None)
    first = rows(logs)
    assert first and {r["mkt_kind"] for r in first} == {"spread", "total"}
    assert all(r["no_fair"] == "fair_not_settled" for r in first)
    assert all(r["would"]["YES"]["would_px"] is None for r in first)
    logs.clear()
    clock.t += 20
    sh.tick(sleep=lambda s: None)
    r = rows(logs)[0]
    assert r["fair_yes"] == "0.51" and r["intl_width"] == "0.02"
    y, n = r["would"]["YES"], r["would"]["NO"]
    # YES: fair .51, 2c edge -> at most .49, never at the ask (.49) -> .48;
    # the touch is .47, so it would JOIN the touch at .47 behind 300
    assert y["max_px"] == "0.48" and y["would_px"] == "0.47"
    assert y["joins_touch"] and y["queue_at_px"] == "300"
    assert D(y["edge_at_touch"]) == D("0.04")
    # NO: fair .49, touch .51 -> no edge; it would rest 4 ticks behind
    assert n["joins_touch"] is False and n["max_px"] == "0.47"
    assert n["why"] == "would_rest_4_ticks_behind"
    assert r["us_bid"] == "0.47" and r["us_ask"] == "0.49"
    assert r["in_play"] is False and "nothing placed" in r["label"]
    M.log("MKT_SHADOW", **r)             # the engine's logger accepts it
    # the book-edge rule is logged side by side and is never a higher bid
    wb = r["would_book"]["YES"]
    assert D(wb["fair"]) == D("0.50") and D(wb["max_px"]) <= D(y["max_px"])
    assert sh.status()["would_bid_at_touch"] >= 1


def test_wide_international_book_gives_no_fair_and_no_would_bid(monkeypatch):
    sh, clock, _s, logs, book = build(monkeypatch, intl=(0.40, 0.60))
    for _ in range(3):
        sh.tick(sleep=lambda s: None)
        clock.t += 20
    r = rows(logs)[-1]
    assert r["no_fair"] == "intl_book_too_wide"
    assert r["would"]["YES"]["would_px"] is None
    assert r["would"]["NO"]["why"] == "no_fair"


def test_modelled_fill_is_labelled_and_only_after_a_would_bid(monkeypatch):
    sh, clock, _s, logs, book = build(monkeypatch)
    sh.tick(sleep=lambda s: None)
    clock.t += 20
    sh.tick(sleep=lambda s: None)
    assert rows(logs, "MKT_SHADOW_FILL") == []
    book["us"] = (0.45, 0.47)            # the ask comes down to our .47
    clock.t += 20
    sh.tick(sleep=lambda s: None)
    f = rows(logs, "MKT_SHADOW_FILL")
    assert f and all(x["side"] == "YES" and x["px"] == "0.47" and
                     "MODELLED" in x["label"] for x in f)
    assert sh.status()["modelled_fills"] == len(f)


def test_would_quote_never_crosses_and_handles_no_room():
    q = MSH.would_quote(D("0.47"), D("0.48"), [], [], D("0.60"), D("0.60"),
                        D("0.01"), D("0.02"))
    assert q["YES"]["max_px"] == "0.47"          # capped below the ask
    q = MSH.would_quote(D("0.01"), D("0.02"), [], [], D("0.02"), D("0.02"),
                        D("0.01"), D("0.02"))
    assert q["YES"]["would_px"] is None and \
        q["YES"]["why"] == "no_admissible_price"


def test_read_error_is_counted_and_nothing_else_happens(monkeypatch):
    sh, clock, _s, logs, _b = build(monkeypatch)
    sh.tick(sleep=lambda s: None)

    def boom(path):
        raise OSError("down")
    sh._clob = boom
    clock.t += 20
    sh.tick(sleep=lambda s: None)
    assert sh.status()["read_errors"] >= 1
    assert any(r.get("skipped", "").startswith("read_error")
               for r in rows(logs))
