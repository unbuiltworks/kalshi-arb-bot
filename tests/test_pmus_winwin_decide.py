"""PMUS_WINWIN_DECIDE in the RN1 sports path: flags-off parity and flag-on engine behaviour."""
from decimal import Decimal as D

import pytest

from src import l5_winwin_decide as W
from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_two_sided import FakeVenue


@pytest.fixture
def eng(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "ON", True)
    monkeypatch.setattr(R, "QTY", D("2"))
    monkeypatch.setattr(M, "TOTAL_CAP", D("50"))
    monkeypatch.setenv(M.ENABLED_ENV, "YES")
    v = FakeVenue()
    v.bid, v.ask = D("0.45"), D("0.47")
    e = M.Engine(v, M.Book(tmp_path / "s.json"))
    e._sleep = lambda s: None
    return e, v


STATES = [  # (slug, YES pos, YES cost, NO pos, NO cost, bid, ask)
    ("aec-flat", 0, "0", 0, "0", "0.45", "0.47"),
    ("aec-heavy", 6, "2.70", 0, "0", "0.45", "0.47"),
    ("aec-pair", 4, "1.80", 4, "2.00", "0.40", "0.43"),
    ("aec-light", 2, "0.90", 5, "2.60", "0.30", "0.33"),
]


def _run(e, v):
    out = []
    for slug, yq, yc, nq, nc, b, a in STATES:
        mk = e.b.m(slug)
        mk["pos"]["YES"], mk["cost"]["YES"] = str(yq), str(yc)
        mk["pos"]["NO"], mk["cost"]["NO"] = str(nq), str(nc)
        v.bid, v.ask = D(b), D(a)
        e.step_market(slug)
        out.append(sorted((o["slug"], o["side"], str(o["px"]), str(o["qty"]), o["open"])
                          for o in v.orders.values()))
    return out


def test_flag_is_off_by_default():
    assert M.WINWIN_DECIDE is False and M.WINWIN_SELECTIVE_COMPLETION is False


def test_flags_off_parity_decision_step_never_called(tmp_path, monkeypatch):
    """Flag off: the same decision inputs give the same orders whether or not the Win-Win module could
    run at all (it is made to raise), i.e. the flag-off path is the unmodified path."""
    runs = []
    for poison in (False, True):
        with monkeypatch.context() as mp:
            mp.setattr(R, "ON", True)
            mp.setattr(R, "QTY", D("2"))
            mp.setattr(M, "TOTAL_CAP", D("50"))
            mp.setenv(M.ENABLED_ENV, "YES")
            if poison:
                def boom(**kw):
                    raise AssertionError("winwin called with flag off")
                mp.setattr(W, "decide", boom)
            v = FakeVenue()
            e = M.Engine(v, M.Book(tmp_path / ("s%d.json" % poison)))
            e._sleep = lambda s: None
            runs.append(_run(e, v))
    assert runs[0] == runs[1]
    assert any(runs[0][-1])


def _fair(e, slug, lo, hi):
    e._rn1_fair = {slug: {"settled": True, "lo": lo, "hi": hi, "mid": lo}}


def test_flag_on_drops_negative_conservative_ev_side_and_keeps_positive(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "WINWIN_DECIDE", True)
    _fair(e, "aec-x", "0.50", "0.50")
    e.step_market("aec-x")
    sides = {(o["side"], o["px"]) for o in v.orders.values() if o["open"]}
    # YES 0.44 vs fair 0.50 kept; NO 0.52 vs NO-fair 0.50 (and 2 lower ticks) is not positive -> dropped
    assert sides == {("YES", D("0.44"))}


def test_flag_on_without_fair_places_no_new_exposure(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "WINWIN_DECIDE", True)
    e.step_market("aec-x")
    assert not any(o["open"] for o in v.orders.values())


def test_flag_on_completion_passes_unchanged_and_unsupported_fails_closed(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "WINWIN_DECIDE", True)
    mk = e.b.m("aec-h")
    mk["pos"]["YES"], mk["cost"]["YES"] = "6", "2.70"
    e.step_market("aec-h")                       # no fair: completion only
    got = {o["side"] for o in v.orders.values() if o["open"] and o["slug"] == "aec-h"}
    assert got == {"NO"}
    monkeypatch.setattr(M.Engine, "winwin_semantics", lambda self, slug: "unsupported_line_market")
    mk2 = e.b.m("aec-h2")
    mk2["pos"]["YES"], mk2["cost"]["YES"] = "6", "2.70"
    e.step_market("aec-h2")
    assert not any(o["open"] for o in v.orders.values() if o["slug"] == "aec-h2")


def test_flag_on_asymmetric_extend_allowed(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "WINWIN_DECIDE", True)
    mk = e.b.m("aec-a")
    mk["pos"]["YES"], mk["cost"]["YES"] = "2", "0.88"
    mk["last_fill_t"] = {}
    _fair(e, "aec-a", "0.55", "0.55")
    e.step_market("aec-a")
    yes = [o for o in v.orders.values() if o["open"] and o["slug"] == "aec-a" and o["side"] == "YES"]
    assert yes, "same-side extension with positive conservative EV is not refused for being unpaired"


def test_winwin_only_narrows(eng, monkeypatch):
    """Flag on never places an order the flag-off path would not (same side, price <= , qty <=)."""
    e, v = eng
    e.step_market("aec-x")
    off = {(o["side"]): (o["px"], o["qty"]) for o in v.orders.values() if o["open"]}
    e2 = M.Engine(FakeVenue(), M.Book(e.b.path.parent / "s2.json"))
    e2._sleep = lambda s: None
    e2.v.bid, e2.v.ask = D("0.45"), D("0.47")
    monkeypatch.setattr(M, "WINWIN_DECIDE", True)
    _fair(e2, "aec-x", "0.49", "0.60")
    e2.step_market("aec-x")
    for o in e2.v.orders.values():
        if o["open"]:
            assert o["side"] in off and o["px"] <= off[o["side"]][0] and o["qty"] <= off[o["side"]][1]


def test_propose_flag_off_by_default():
    assert M.WINWIN_PROPOSE is False


def test_propose_raises_to_touch_through_final_gate(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "WINWIN_DECIDE", True)
    monkeypatch.setattr(M, "WINWIN_PROPOSE", True)
    _fair(e, "aec-x", "0.50", "0.50")
    calls = []
    real = M.Engine.final_gate

    def spy(self, *a, **k):
        calls.append(a)
        return real(self, *a, **k)
    monkeypatch.setattr(M.Engine, "final_gate", spy)
    e.step_market("aec-x")
    sides = {(o["side"], o["px"]) for o in v.orders.values() if o["open"]}
    assert sides == {("YES", D("0.45"))}              # 0.44 -> best bid 0.45, EV 0.05 > 0
    assert any(a[2] == D("0.45") for a in calls)      # the raise was re-gated before placement


def test_propose_raise_refused_by_gate_keeps_filter_price(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "WINWIN_DECIDE", True)
    monkeypatch.setattr(M, "WINWIN_PROPOSE", True)
    _fair(e, "aec-x", "0.50", "0.50")
    real = M.Engine.final_gate
    monkeypatch.setattr(M.Engine, "final_gate",
                        lambda self, slug, side, px, *a, **k: "test_refusal" if D(str(px)) == D("0.45")
                        else real(self, slug, side, px, *a, **k))
    e.step_market("aec-x")
    assert {(o["side"], o["px"]) for o in v.orders.values() if o["open"]} == {("YES", D("0.44"))}


def test_propose_no_raise_while_rn1_pricing_layer_on(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "WINWIN_DECIDE", True)
    monkeypatch.setattr(M, "WINWIN_PROPOSE", True)
    _fair(e, "aec-x", "0.50", "0.50")
    monkeypatch.setattr(M, "RN1_ADAPTIVE_SIZE", True)
    q = {}
    tg = {"px": D("0.44"), "qty": D("2"), "role": "open", "why": None}
    out = e.winwin_propose("aec-x", e.b.m("aec-x"), {"min_qty": D("1")}, D("0.01"), {"YES": tg, "NO": None}, q,
                           {"bid": D("0.45"), "ask": D("0.47")})
    assert out["YES"]["px"] == D("0.44") and q["winwin_propose"][0]["refused"] == "rn1_pricing_layer_on"
