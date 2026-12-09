"""PMUS_SUBMIT_SPEC_CHECK (default OFF): the price tick and the minimum
quantity are checked against a FRESH venue spec at the submission
boundary, Engine.place, for every stage (opening, extension, completion,
exit, batched). Unknown / stale / incomplete spec or an off-grid order
refuses; nothing is rounded; at most one budgeted spec read is asked."""
import json
import types
from decimal import Decimal as D

import pytest

from src import pmus_batch_orders as BO
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_final_gate import g, S1, S2, sent  # noqa: F401

PRE = "PMUS_TWO_SIDED "
V = M.submit_spec_violation


def lines(capsys):
    return [json.loads(l[len(PRE):])
            for l in capsys.readouterr().out.splitlines()
            if l.startswith(PRE)]


def reasons(capsys):
    return [r["reason"] for r in lines(capsys)
            if r["kind"] == "place_refused_submit_spec"]


def spec(tick="0.01", mq="1", **kw):
    return {"tick": D(tick), "min_qty": D(mq), **kw}


@pytest.fixture
def on(g, monkeypatch):
    """Flag on; the venue HOLDS a fresh spec for S1 and counts every
    Venue.spec() call (each one stands for a possible gateway read)."""
    e, v = g
    monkeypatch.setattr(M, "SUBMIT_SPEC_CHECK", True)
    monkeypatch.setattr(M, "SUBMIT_SPEC_MAX_AGE_S", 60.0)
    v._spec = {S1: (M.time.monotonic(), spec())}
    v.reads, v.refresh = [], None

    def spec_(slug):
        v.reads.append(slug)
        if v.refresh is not None:
            v._spec[slug] = (M.time.monotonic(), v.refresh)
        hit = v._spec.get(slug)
        return hit[1] if hit else None
    v.spec = spec_
    return e, v


def hold_yes(e, slug=S1):
    mk = e.b.m(slug)
    mk["pos"]["YES"], mk["cost"]["YES"] = D("1"), D("0.47")
    return mk


# ---------------------------------------------------------------- default
def test_flag_is_off_by_default_and_only_exact_1_enables():
    import os
    import subprocess
    import sys
    assert M.SUBMIT_SPEC_CHECK is False
    code = ("from src import pmus_sports_two_sided as M;"
            "print(M.SUBMIT_SPEC_CHECK)")
    for raw, want in (("1", "True"), ("true", "False"), (" 1", "False"),
                      (None, "False")):
        env = {k: v_ for k, v_ in os.environ.items()
               if k != "PMUS_SUBMIT_SPEC_CHECK"}
        if raw is not None:
            env["PMUS_SUBMIT_SPEC_CHECK"] = raw
        out = subprocess.run([sys.executable, "-c", code], env=env,
                             capture_output=True, text=True, timeout=120)
        assert out.stdout.strip().splitlines()[-1] == want, out.stderr


def test_max_age_env(monkeypatch):
    assert M.SUBMIT_SPEC_MAX_AGE_S == 60.0
    for raw, want in (("30", 30.0), ("", 60.0), ("x", 60.0), ("0", 60.0),
                      ("-5", 60.0), ("inf", 60.0), ("nan", 60.0)):
        monkeypatch.setenv("PMUS_SUBMIT_SPEC_MAX_AGE_S", raw)
        assert M._submit_spec_max_age() == want


# ------------------------------------------------------------ pure rules
@pytest.mark.parametrize("px,tick,ok", [
    ("0.47", "0.01", True), ("0.475", "0.01", False),
    ("0.475", "0.005", True), ("0.4701", "0.005", False),
    ("0.3", "0.1", True), ("0.30", "0.001", True),
    ("0.470000000000000001", "0.01", False)])
def test_price_on_and_off_tick(px, tick, ok):
    why = V(spec(tick), 1.0, D(px), D("1"), 60.0)
    assert (why is None) is ok
    assert ok or why.startswith("price_off_tick")


def test_float_inputs_are_compared_as_decimals():
    # 0.07 / 0.01 is 7.000000000000001 in binary floats; 0.29 % 0.01 != 0
    for px in (0.07, 0.29, 0.57, 0.58):
        assert V({"tick": 0.01, "min_qty": 1.0}, 1.0, px, 1.0, 60.0) is None
    assert V({"tick": 0.01, "min_qty": 1}, 1.0, 0.295, 1, 60.0).startswith(
        "price_off_tick")


@pytest.mark.parametrize("qty,mq,why", [
    ("1", "1", None), ("5", "1", None), ("0.5", "1", "qty_below_minimum"),
    ("4", "5", "qty_below_minimum"), ("7", "5", None),
    # no step is inferred from the minimum: at or above it, a fractional
    # quantity is not refused (the venue is the judge of its own step)
    ("1.5", "1", None), ("5.5", "5", None), ("180.71", "1", None),
    ("0.01", "0.01", None), ("0.4", "0.01", None), ("1.37", "0.01", None),
    ("0.20", "0.01", None), ("61.77", "0.01", None),
    ("0.005", "0.01", "qty_below_minimum"),
    ("0.405", "0.01", None), ("0.3", "0.2", None), ("0.4", "0.2", None)])
def test_quantity_minimum_only_no_inferred_step(qty, mq, why):
    got = V(spec(mq=mq), 1.0, D("0.47"), D(qty), 60.0)
    assert got is None if why is None else got.startswith(why)


def test_no_reason_names_an_inferred_fraction_rule():
    import inspect
    src = inspect.getsource(V)
    assert "qty_fractional" not in src


def test_only_an_explicit_step_in_the_spec_is_enforced():
    s = spec(mq="1", qty_step="0.5")
    assert V(s, 1.0, D("0.47"), D("1.5"), 60.0) is None
    assert V(s, 1.0, D("0.47"), D("1.25"), 60.0).startswith("qty_off_step")
    assert V(spec(qty_step=None), 1.0, D("0.47"), D("1"), 60.0) == \
        "qty_step_unreadable"
    s = spec(mq="0.01", qty_step="0.01")
    assert V(s, 1.0, D("0.47"), D("0.40"), 60.0) is None
    assert V(s, 1.0, D("0.47"), D("0.405"), 60.0).startswith("qty_off_step")


def test_the_venue_spec_read_sets_no_step(monkeypatch):
    """Venue._spec_fetch holds tick + min_qty only: no step is invented."""
    import inspect
    src = inspect.getsource(M.Venue._spec_fetch)
    assert "qty_step" not in src


def test_stale_unknown_and_missing_fields():
    ok = (D("0.47"), D("1"), 60.0)
    assert V(spec(), 59.9, *ok) is None
    assert V(spec(), 60.0, *ok).startswith("spec_stale")
    assert V(spec(), float("nan"), *ok).startswith("spec_stale")
    assert V(None, 1.0, *ok) == "spec_unknown"
    assert V(spec(), None, *ok) == "spec_unknown"
    assert V("x", 1.0, *ok) == "spec_unknown"
    for bad in ({"min_qty": D("1")}, spec(tick_source="default"),
                {"tick": None, "min_qty": D("1")}, spec("0"), spec("1"),
                spec("-0.01"), {"tick": "x", "min_qty": D("1")},
                {"tick": D("NaN"), "min_qty": D("1")},
                {"tick": True, "min_qty": D("1")}):
        assert V(bad, 1.0, *ok) == "tick_missing", bad
    for bad in ({"tick": D("0.01")}, spec(min_qty_source="default"),
                {"tick": D("0.01"), "min_qty": None}, spec(mq="0"),
                spec(mq="-1"), {"tick": D("0.01"), "min_qty": "x"}):
        assert V(bad, 1.0, *ok) == "min_qty_missing", bad
    for px, q in (("NaN", "1"), ("0.47", "NaN"), ("0", "1"), ("0.47", "0"),
                  ("0.47", "-1")):
        assert V(spec(), 1.0, D(px), D(q), 60.0) == "order_unreadable"


# ------------------------------------------------------ at the boundary
def test_on_tick_order_is_sent_with_no_read(on, capsys):
    e, v = on
    e.place(S1, "YES", D("0.47"), D("1"), "rn1_open")
    assert sent(v) == [(S1, "YES", "0.47", "1")]
    assert v.reads == [] and reasons(capsys) == []


def test_off_tick_is_refused_never_rounded(on, capsys):
    e, v = on
    e.place(S1, "YES", D("0.475"), D("1"), "rn1_open")
    e.place(S1, "YES", D("0.4701"), D("1"), "rn1_extend")
    assert sent(v) == [] and v.reads == []
    rows = [r for r in lines(capsys)
            if r["kind"] == "place_refused_submit_spec"]
    assert [r["reason"].split(":")[0] for r in rows] == ["price_off_tick"] * 2
    r = rows[0]
    assert (r["slug"], r["side"], r["px"], r["qty"], r["stage"]) == \
        (S1, "YES", "0.475", "1", "rn1_open")
    assert r["max_age_s"] == 60.0 and r["spec_age_s"] is not None
    assert e.reserved_orders(S1) == []          # nothing reserved


def test_half_cent_market_accepts_half_cent_prices(on):
    e, v = on
    v._spec[S1] = (M.time.monotonic(), spec("0.005"))
    e.place(S1, "YES", D("0.475"), D("1"), "rn1_open")
    assert sent(v) == [(S1, "YES", "0.475", "1")]


def test_below_minimum_is_refused(on, capsys, monkeypatch):
    e, v = on
    e.place(S1, "YES", D("0.47"), D("0.5"), "rn1_open")      # min 1
    v._spec[S1] = (M.time.monotonic(), spec(mq="5"))
    e.place(S1, "YES", D("0.47"), D("1"), "rn1_open")        # min 5
    assert sent(v) == []
    got = [r.split(":")[0] for r in reasons(capsys)]
    assert got == ["qty_below_minimum"] * 2


def test_fractional_quantities_at_or_above_the_minimum_are_sent(on, capsys):
    """0.01-quantized engine quantities (BB_QTY_STEP) on a 0.01-minimum
    market, as the venue has acknowledged live; nothing is refused for
    being fractional and nothing is rounded."""
    e, v = on
    v._spec[S1] = (M.time.monotonic(), spec(mq="0.01"))
    e.place(S1, "YES", D("0.47"), D("0.40"), "rn1_open")
    e.place(S1, "YES", D("0.46"), D("0.20"), "rn1_extend")
    assert sent(v) == [(S1, "YES", "0.47", "0.40"),
                       (S1, "YES", "0.46", "0.20")]
    assert reasons(capsys) == []


def test_an_explicit_step_refuses_at_the_boundary(on, capsys):
    e, v = on
    v._spec[S1] = (M.time.monotonic(), spec(mq="0.01", qty_step="0.01"))
    e.place(S1, "YES", D("0.46"), D("0.405"), "rn1_open")
    assert sent(v) == []
    assert reasons(capsys)[-1].startswith("qty_off_step")


def test_completions_pass_the_same_check(on, capsys):
    e, v = on
    stage = "two_sided_complete"
    assert M.is_completion_stage(stage)
    hold_yes(e)
    e.place(S1, "NO", D("0.405"), D("1"), stage)             # off tick
    assert sent(v) == []
    assert reasons(capsys)[-1].startswith("price_off_tick")
    v._spec[S1] = (M.time.monotonic() - 61, spec())           # stale, and
    v.refresh = None                                          # not renewed
    e.place(S1, "NO", D("0.40"), D("1"), stage)
    assert sent(v) == [] and v.reads == [S1]
    assert reasons(capsys)[-1].startswith("spec_stale")
    v._spec[S1] = (M.time.monotonic(), spec())
    e.place(S1, "NO", D("0.40"), D("1"), stage)
    assert sent(v) == [(S1, "NO", "0.40", "1")]


def test_stale_spec_is_asked_for_once_and_refused_if_still_stale(on, capsys):
    e, v = on
    v._spec[S1] = (M.time.monotonic() - 61, spec())
    e.place(S1, "YES", D("0.47"), D("1"), "rn1_open")
    assert sent(v) == [] and v.reads == [S1]                  # ONE ask
    r = [x for x in lines(capsys)
         if x["kind"] == "place_refused_submit_spec"][-1]
    assert r["reason"].startswith("spec_stale") and r["spec_age_s"] >= 61


def test_stale_spec_renewed_through_venue_spec_is_judged_fresh(on, capsys):
    e, v = on
    v._spec[S1] = (M.time.monotonic() - 61, spec())
    v.refresh = spec("0.005")                 # the venue's tick changed
    e.place(S1, "YES", D("0.475"), D("1"), "rn1_open")
    assert sent(v) == [(S1, "YES", "0.475", "1")] and v.reads == [S1]
    v._spec[S1] = (M.time.monotonic() - 61, spec("0.005"))
    v.refresh = spec("0.01")
    e.place(S1, "YES", D("0.465"), D("1"), "rn1_extend")
    assert len(sent(v)) == 1 and v.reads == [S1, S1]
    assert reasons(capsys)[-1].startswith("price_off_tick")


def test_unknown_spec_is_refused(on, capsys, monkeypatch):
    e, v = on
    e.place(S2, "YES", D("0.47"), D("1"), "rn1_open")        # none held
    assert v.reads == [S2]
    v._spec[S1] = (M.time.monotonic(), None)                 # not open
    e.place(S1, "YES", D("0.47"), D("1"), "rn1_open")
    v._spec[S1] = "garbage"
    e.place(S1, "YES", D("0.47"), D("1"), "rn1_open")
    del v._spec                                              # no memory
    e.place(S1, "YES", D("0.47"), D("1"), "rn1_open")
    assert sent(v) == []
    assert reasons(capsys) == ["spec_unknown"] * 3 + [
        "spec_read_failed:AttributeError"]


def test_a_failing_spec_read_refuses(on, capsys):
    e, v = on
    v._spec[S1] = (M.time.monotonic() - 61, spec())

    def boom(slug):
        raise RuntimeError("gateway")
    v.spec = boom
    e.place(S1, "YES", D("0.47"), D("1"), "rn1_open")
    assert sent(v) == []
    assert reasons(capsys) == ["spec_read_failed:RuntimeError"]


def test_missing_fields_are_refused(on, capsys):
    e, v = on
    for s in (spec(tick_source="default"), spec(min_qty_source="default"),
              {"tick": D("0.01")}, {"min_qty": D("1")}):
        v._spec[S1] = (M.time.monotonic(), s)
        e.place(S1, "YES", D("0.47"), D("1"), "rn1_open")
    assert sent(v) == [] and v.reads == []
    assert reasons(capsys) == ["tick_missing", "min_qty_missing",
                               "min_qty_missing", "tick_missing"]


def test_max_age_is_configurable(on, capsys, monkeypatch):
    e, v = on
    monkeypatch.setattr(M, "SUBMIT_SPEC_MAX_AGE_S", 10.0)
    v._spec[S1] = (M.time.monotonic() - 11, spec())
    e.place(S1, "YES", D("0.47"), D("1"), "rn1_open")
    assert sent(v) == [] and reasons(capsys)[-1].startswith("spec_stale")
    v._spec[S1] = (M.time.monotonic() - 9, spec())
    e.place(S1, "YES", D("0.47"), D("1"), "rn1_open")
    assert len(sent(v)) == 1


def test_batched_orders_are_checked_before_they_are_queued(on, capsys,
                                                           monkeypatch):
    e, v = on
    monkeypatch.setattr(BO, "ON", True)
    BO.begin(e)
    e.place(S1, "YES", D("0.475"), D("1"), "rn1_open")       # off tick
    e.place(S1, "YES", D("0.47"), D("1"), "rn1_open")
    q = e._batch_q
    e._batch_q = None
    assert [(o["px"], o["qty"]) for o in q] == [(D("0.47"), D("1"))]
    assert reasons(capsys)[0].startswith("price_off_tick")


# ------------------------------------------------------- flag-off parity
def _run(e, v):
    hold_yes(e, S2)
    e.place(S1, "YES", D("0.475"), D("1"), "rn1_open")       # off tick
    e.place(S1, "YES", D("0.47"), D("0.5"), "rn1_extend")    # below min
    e.place(S2, "NO", D("0.405"), D("1"), "two_sided_complete")
    e.place(S1, "YES", D("0.46"), D("1"), "rn1_open")


def test_flag_off_parity(g, capsys, monkeypatch):
    """Off: no spec is looked at (the venue has no _spec and its spec()
    raises), nothing is logged about it, the same orders leave."""
    e, v = g
    assert M.SUBMIT_SPEC_CHECK is False
    calls = []
    monkeypatch.setattr(M.Engine, "submit_spec_block",
                        lambda *a, **k: calls.append(a) or ("x", None))
    v.spec = lambda slug: (_ for _ in ()).throw(AssertionError("read"))
    assert not hasattr(v, "_spec")
    _run(e, v)
    out = lines(capsys)
    assert calls == []
    assert not [r for r in out if "submit_spec" in r["kind"]]
    assert sent(v) == [(S1, "YES", "0.475", "1"), (S1, "YES", "0.47", "0.5"),
                       (S2, "NO", "0.405", "1"), (S1, "YES", "0.46", "1")]
    assert [r["kind"] for r in out if r["kind"] == "ORDER"] == ["ORDER"] * 4


def test_flag_on_with_valid_orders_logs_and_sends_exactly_as_off(
        g, capsys, monkeypatch, tmp_path):
    def run(flag):
        e, v = g
        v.orders.clear()
        v.n = 0
        e.b.d["markets"].clear()
        monkeypatch.setattr(M, "SUBMIT_SPEC_CHECK", flag)
        now = M.time.monotonic()
        v._spec = {S1: (now, spec()), S2: (now, spec())}
        hold_yes(e, S2)
        e.place(S1, "YES", D("0.47"), D("1"), "rn1_open")
        e.place(S2, "NO", D("0.40"), D("1"), "two_sided_complete")
        # (a once-per-process notice may precede the first run only)
        rows = [r for r in lines(capsys)
                if r["kind"] != "shared_halt_not_configured"]
        for r in rows:
            r.pop("t", None)
        return sent(v), rows
    off, on_ = run(False), run(True)
    assert off == on_ and len(off[0]) == 2


# ------------------------------------------------- the Venue's own spec
class Gw:
    def __init__(self, market):
        self.market, self.sent = market, []

    def http_get_json(self, path, timeout=None):
        self.sent.append(path)
        return {"market": self.market}


def _venue(monkeypatch, market, now):
    monkeypatch.setattr(M, "RC5_PUBLIC_RPS", 0.0)
    monkeypatch.setattr(M, "REWARD_LEDGER", False)
    monkeypatch.setattr(M.time, "monotonic", lambda: now[0])
    v = object.__new__(M.Venue)
    v.gw = Gw(dict({"active": True, "closed": False, "archived": False},
                   **market))
    v.q1 = types.SimpleNamespace(
        _d=lambda x: None if x is None else D(str(x)))
    v._spec = {}
    return v


FULL = {"orderPriceMinTickSize": "0.01", "minimumTradeQty": "1"}


def test_spec_dict_is_unchanged_when_off(monkeypatch):
    now = [1000.0]
    for market, want in (
            (FULL, {"tick": D("0.01"), "min_qty": D("1")}),
            ({"orderPriceMinTickSize": "0.01"},
             {"tick": D("0.01"), "min_qty": D("1")}),
            ({"minimumTradeQty": "1"},
             {"tick": D("0.01"), "min_qty": D("1"),
              "tick_source": "default"})):
        v = _venue(monkeypatch, market, now)
        assert v.spec(S1) == want


def test_missing_venue_fields_are_marked_when_on(monkeypatch):
    monkeypatch.setattr(M, "SUBMIT_SPEC_CHECK", True)
    now = [1000.0]
    ok = (D("0.47"), D("1"), 60.0)
    v = _venue(monkeypatch, FULL, now)
    assert v.spec(S1) == {"tick": D("0.01"), "min_qty": D("1")}
    assert V(v.spec(S1), 0.0, *ok) is None
    v = _venue(monkeypatch, {"orderPriceMinTickSize": "0.01"}, now)
    assert v.spec(S1)["min_qty_source"] == "default"
    assert V(v.spec(S1), 0.0, *ok) == "min_qty_missing"
    v = _venue(monkeypatch, {"orderPriceMinTickSize": "0.01",
                             "minimumTradeQty": "0"}, now)
    assert V(v.spec(S1), 0.0, *ok) == "min_qty_missing"
    v = _venue(monkeypatch, {"minimumTradeQty": "1"}, now)
    assert V(v.spec(S1), 0.0, *ok) == "tick_missing"


def test_no_extra_gateway_reads_with_a_real_venue_spec(g, monkeypatch,
                                                      capsys):
    """Engine.place with a real Venue.spec behind it: no read while the
    held spec is fresh; exactly one once it is 60 s old."""
    e, fv = g
    monkeypatch.setattr(M, "SUBMIT_SPEC_CHECK", True)
    now = [1000.0]
    v = _venue(monkeypatch, FULL, now)
    fv._spec = v._spec
    fv.spec = v.spec
    assert v.spec(S1) is not None and len(v.gw.sent) == 1   # the pricing read
    for i in range(5):
        now[0] += 10
        e.place(S1, "YES", D("0.4%d" % i), D("1"), "rn1_open")
    assert len(sent(fv)) == 5 and len(v.gw.sent) == 1        # none added
    now[0] += 20                                             # 70 s old
    e.place(S1, "YES", D("0.39"), D("1"), "rn1_open")
    assert len(sent(fv)) == 6 and len(v.gw.sent) == 2        # exactly one
    v.gw.market["active"] = False                            # market shut
    now[0] += 61
    e.place(S1, "YES", D("0.38"), D("1"), "rn1_open")
    assert len(sent(fv)) == 6 and len(v.gw.sent) == 3
    assert reasons(capsys) == ["spec_unknown"]
