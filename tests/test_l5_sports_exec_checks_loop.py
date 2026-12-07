"""Integrated engine-loop tests (Engine.step_market, no network, no orders,
no money) for the two default-off execution checks:

  PMUS_SUBMIT_SPEC_CHECK   opening / extension / pairing / completion / exit
                           decided by the real loop pass with a fresh venue
                           spec and exactly as with the flag off; a stale,
                           unknown or incomplete spec and an off-tick price
                           refuse with nothing reserved and nothing sent.
  PMUS_FAIR_QUARANTINE     the 7 Dec table-tennis incident end to end: a
                           real IntlGuard book -> intl_fair -> the best-bid
                           admission; per market, tightening only.

Also: the combo RFQ maker cannot write unless its mode is exactly "live".
"""
import json
from decimal import Decimal as D

import pytest

from src import pmus_combo_maker as CM
from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from src import pmus_sports_xv as XV
from tests import test_pmus_combo_maker as TCM
from tests import test_pmus_edge_taker as ET
from tests import test_pmus_sports_completion as TC
from tests.test_pmus_best_bid_20261130 import PROB, _fill, bb  # noqa: F401
from tests.test_pmus_sports_two_sided import (  # noqa: F401
    independent_fair)
from tests.test_pmus_best_bid_acq_simple import _simple
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, resting)

PRE = "PMUS_TWO_SIDED "
SLUG2 = SLUG[:-1] + ("7" if SLUG[-1] != "7" else "8")


def rows(capsys):
    out = []
    for l in capsys.readouterr().out.splitlines():
        if l.startswith(PRE):
            r = json.loads(l[len(PRE):])
            r.pop("t", None)
            out.append(r)
    return out


def kinds(rs, kind):
    return [r for r in rs if r["kind"] == kind]


def orders(rs):
    return [(r["side"], r["px"], r["qty"], r["stage"], r.get("action"))
            for r in kinds(rs, "ORDER")]


def venue_memory(v, monkeypatch, tick="0.01", mq="0.01", slugs=(SLUG,)):
    """Give the fake venue the real Venue's spec memory: spec() serves the
    held entry while it is younger than 60 s, else reads the 'market'
    (v.market: a spec dict, None = not open, or an exception to raise) --
    unless v.defer (the read budget deferred it: the old entry is served
    and stays old). v.reads counts the market reads."""
    v.market = {"tick": D(tick), "min_qty": D(mq)}
    v._spec, v.reads, v.defer = {}, [], False

    def spec(slug):
        hit = v._spec.get(slug)
        if hit and (M.time.monotonic() - hit[0] < 60.0 or v.defer):
            return hit[1]
        v.reads.append(slug)
        if isinstance(v.market, Exception):
            raise v.market
        out = None if v.market is None else dict(v.market)
        v._spec[slug] = (M.time.monotonic(), out)
        return out
    monkeypatch.setattr(v, "spec", spec)
    for s in slugs:
        spec(s)
    v.reads.clear()


def nothing_left(e, v):
    assert [o for o in v.orders.values()] == []
    assert e.reserved_orders() == []


# =================================================== PMUS_SUBMIT_SPEC_CHECK
def _maker_cycle(e, v, box, monkeypatch):
    """Best-bid simple favourite: open, extension, pairing hedge and a
    further extension, 0.20-contract clips on a 0.01-minimum market."""
    _simple(monkeypatch, edge="0", clip="0.2", min_qty="0.01", v=v)
    venue_memory(v, monkeypatch)
    box["prob"] = dict(PROB, p=D("0.61"), lo=D("0.60"), hi=D("0.62"))
    v.bid, v.ask = D("0.52"), D("0.53")
    e.step_market(SLUG)
    _fill(v, "YES")
    e.step_market(SLUG)
    e.step_market(SLUG)
    _fill(v, "YES")
    box["prob"] = dict(PROB, p=D("0.51"), lo=D("0.50"), hi=D("0.52"))
    for _ in range(3):
        e.step_market(SLUG)


@pytest.mark.parametrize("flag", [False, True])
def test_loop_open_extend_pair_fractional(bb, monkeypatch, capsys,  # noqa
                                          flag):
    e, v, box = bb
    monkeypatch.setattr(M, "SUBMIT_SPEC_CHECK", flag)
    _maker_cycle(e, v, box, monkeypatch)
    rs = rows(capsys)
    assert orders(rs) == [
        ("YES", "0.52", "0.20", "rn1_open", None),
        ("YES", "0.52", "0.20", "rn1_extend", None),
        ("NO", "0.45", "0.20", "rn1_open", None),
        ("YES", "0.51", "0.20", "rn1_extend", None)]
    assert not kinds(rs, "place_refused_submit_spec")
    assert v.reads == []            # the check itself asked for no read
    assert e.reserved_orders() == []


def test_loop_flag_on_is_identical_to_flag_off(tmp_path, monkeypatch,
                                               capsys, request):
    """Same pass, same venue, both settings: identical log rows, orders and
    book (valid specs: the check changes nothing)."""
    got = {}
    for flag in (False, True):
        with monkeypatch.context() as mp:
            e, v = _fresh_engine(tmp_path / str(flag), mp)
            box = _best_bid(e, mp)
            mp.setattr(M, "SUBMIT_SPEC_CHECK", flag)
            _maker_cycle(e, v, box, mp)
            rs = [r for r in rows(capsys)
                  if r["kind"] != "shared_halt_not_configured"]
            for r in rs:
                r.pop("order_id", None)
            got[flag] = (rs, resting(v), json.dumps(
                e.b.d["markets"][SLUG]["pos"], sort_keys=True))
    assert got[False] == got[True]
    assert len(orders(got[True][0])) == 4


def _fresh_engine(path, mp):
    from tests import test_pmus_sports_continuous_controller as CCT
    path.mkdir(parents=True, exist_ok=True)
    return CCT.eng.__wrapped__(path, mp) if hasattr(CCT.eng, "__wrapped__") \
        else _eng_copy(path, mp)


def _eng_copy(path, mp):
    """The continuous-controller engine fixture, built by hand."""
    from tests.test_pmus_sports_continuous_controller import Guard
    from tests.test_pmus_sports_two_sided import FakeVenue
    mp.setattr(R, "ON", True)
    mp.setattr(M, "TOTAL_CAP", D("200"))
    mp.setattr(M, "SLATE", "both")
    mp.setenv(M.ENABLED_ENV, "YES")
    mp.delenv(M.SUBMISSION_LOCK_ENV, raising=False)
    mp.delenv(M.STALL_DRILL_ENV, raising=False)
    mp.setitem(M._LOOP, "beat", None)
    mp.setitem(M._LOOP, "thread", None)
    mp.setitem(M._LOOP, "max_gap", 0.0)
    mp.setattr(M, "RN1_FAIR_STABLE_S", 0.0)
    for name, val in (("RESIDUAL_CAP_USD", "20"), ("PER_MARKET_USD", "40"),
                      ("TOTAL_SPEND_USD", "200"),
                      ("TOTAL_UNMATCHED_USD", "100")):
        mp.setattr(R, name, D(val))
    mp.setattr(M, "RN1_PREGAME_QTY", D("10"))
    mp.setattr(M, "RN1_LIVE_QTY", D("4"))
    v = FakeVenue()
    v.states = {}
    v.bid, v.ask = D("0.48"), D("0.50")
    e = M.Engine(v, M.Book(path / "s.json"))
    e.guard = Guard(0.49)
    return e, v


def _best_bid(e, mp):
    mp.setattr(M, "BEST_BID_MODE", True)
    mp.setattr(M, "BEST_BID_AS_USD", D("0.01"))
    mp.setattr(M, "BEST_BID_MIN_EDGE_USD", D("0.01"))
    mp.setattr(R, "QTY", D("3"))
    e.guard = None
    box = {"prob": dict(PROB)}
    mp.setattr(e, "rn1_directional_prob", lambda slug: box["prob"])
    return box


@pytest.mark.parametrize("flag", [False, True])
def test_loop_completion_stage(tmp_path, monkeypatch, capsys, flag):
    """The shared stranded-leg policy route: both legs open, YES fills, the
    loop sends the NO completion (a completion stage)."""
    monkeypatch.setenv(TC.CP.POLICY_ENV, "ON")
    monkeypatch.setattr(M, "RECOVERY_ON", True)
    monkeypatch.setattr(M, "COMPLETION_POLICY_ON", True)
    monkeypatch.setattr(M, "OPEN_POLICY", "two_sided")
    monkeypatch.setattr(M, "SUBMIT_SPEC_CHECK", flag)
    v = TC.FakeVenue()                                   # YES 0.44 / 0.46
    e = M.Engine(v, M.Book(tmp_path / "s.json"))
    venue_memory(v, monkeypatch, mq="1", slugs=("aec-x",))
    e.select(v.account())
    e.step_market("aec-x")
    yes = next(k for k, o in v.orders.items() if o["open"] and
               o["side"] == "YES")
    v.orders[yes].update(filled=D("1"), open=False)
    for _ in range(3):
        e.step_market("aec-x")
    rs = rows(capsys)
    st = [o[3] for o in orders(rs)]
    assert len(st) >= 3 and M.is_completion_stage(st[-1]), st
    assert not M.is_completion_stage(st[0])
    assert not kinds(rs, "place_refused_submit_spec")
    comp = [o for o in v.orders.values() if o["open"] and o["side"] == "NO"]
    assert comp and all(D(str(o["px"])) <= D("0.55") for o in comp)
    test_loop_completion_stage.seen = getattr(
        test_loop_completion_stage, "seen", {})
    test_loop_completion_stage.seen[flag] = orders(rs)
    if len(test_loop_completion_stage.seen) == 2:
        s = test_loop_completion_stage.seen
        assert s[False] == s[True]


@pytest.mark.parametrize("flag", [False, True])
def test_loop_taker_entry_and_exit_sell(bb, monkeypatch, capsys,  # noqa
                                        flag):
    """PMUS_EDGE_TAKER through the loop: the entry and the position-reducing
    SELL exit both pass the boundary check with a fresh spec."""
    c = ET._clock(monkeypatch)
    e, v, box = ET._setup(bb, monkeypatch)
    monkeypatch.setattr(M, "SUBMIT_SPEC_CHECK", flag)
    venue_memory(v, monkeypatch)
    ET._enter(e, v, box)
    box["prob"] = ET._prob("0.54")
    c["t"] += 5
    e.step_market(SLUG)
    rs = rows(capsys)
    assert orders(rs) == [
        ("YES", "0.56", "1.78", "edge_taker_open", None),
        ("YES", "0.55", "1.78", "edge_taker_exit", "SELL")]
    assert not kinds(rs, "place_refused_submit_spec")


# ----------------------------------------------------- fail-closed paths
def _first_pass(bb, monkeypatch):  # noqa: F811
    e, v, box = bb
    monkeypatch.setattr(M, "SUBMIT_SPEC_CHECK", True)
    monkeypatch.setattr(M, "SUBMIT_SPEC_MAX_AGE_S", 60.0)
    _simple(monkeypatch, edge="0", clip="0.2", min_qty="0.01", v=v)
    venue_memory(v, monkeypatch)
    box["prob"] = dict(PROB, p=D("0.61"), lo=D("0.60"), hi=D("0.62"))
    v.bid, v.ask = D("0.52"), D("0.53")
    return e, v


def _refused(capsys, why):
    rs = rows(capsys)
    ref = kinds(rs, "place_refused_submit_spec")
    assert ref and all(r["reason"].startswith(why) for r in ref), ref
    assert not kinds(rs, "ORDER")
    return ref


def test_loop_stale_spec_refuses(bb, monkeypatch, capsys):  # noqa: F811
    """The held spec is 61 s old and the budget defers its renewal: the
    loop still decides (on the old spec), the boundary refuses."""
    e, v = _first_pass(bb, monkeypatch)
    at, sp = v._spec[SLUG]
    v._spec[SLUG] = (at - 61.0, sp)
    v.defer = True
    for _ in range(3):
        e.step_market(SLUG)
    ref = _refused(capsys, "spec_stale")
    assert ref[0]["stage"] == "rn1_open" and ref[0]["qty"] == "0.20"
    nothing_left(e, v)
    assert v.reads == []


def test_loop_stale_spec_renewed_is_sent(bb, monkeypatch, capsys):  # noqa
    e, v = _first_pass(bb, monkeypatch)
    at, sp = v._spec[SLUG]
    v._spec[SLUG] = (at - 61.0, sp)
    e.step_market(SLUG)
    assert orders(rows(capsys)) == [("YES", "0.52", "0.20", "rn1_open", None)]
    assert v.reads == [SLUG]        # the loop's own renewal, nothing extra


def test_loop_unknown_spec_refuses(bb, monkeypatch, capsys):  # noqa: F811
    """A venue that answers spec() but holds nothing for the market."""
    e, v = _first_pass(bb, monkeypatch)
    held = dict(v._spec[SLUG][1])
    v._spec = {}
    monkeypatch.setattr(v, "spec", lambda slug: dict(held))
    for _ in range(2):
        e.step_market(SLUG)
    _refused(capsys, "spec_unknown")
    nothing_left(e, v)


def test_loop_failing_spec_read_refuses(bb, monkeypatch, capsys):  # noqa
    e, v = _first_pass(bb, monkeypatch)
    held = dict(v._spec[SLUG][1])
    at = v._spec.pop(SLUG)[0]
    n = {"n": 0}

    def spec(slug):
        n["n"] += 1
        if n["n"] % 2 == 1:
            return dict(held)       # the loop's read at the top of the step
        raise OSError("gateway")    # the boundary's single renewal
    monkeypatch.setattr(v, "spec", spec)
    e.step_market(SLUG)
    _refused(capsys, "spec_read_failed")
    nothing_left(e, v)
    assert at is not None


@pytest.mark.parametrize("extra, why", [
    ({"tick_source": "default"}, "tick_missing"),
    ({"min_qty_source": "default"}, "min_qty_missing"),
    ({"tick": None}, "tick_missing"),
    ({"min_qty": None}, "min_qty_missing")])
def test_loop_missing_fields_refuse(bb, monkeypatch, capsys,  # noqa: F811
                                    extra, why):
    e, v = _first_pass(bb, monkeypatch)
    at, sp = v._spec[SLUG]
    seen = dict(sp)                 # what the loop decides on
    v._spec[SLUG] = (at, dict(sp, **extra))
    real = v.spec
    monkeypatch.setattr(v, "spec", lambda slug: (real(slug), dict(seen))[1])
    for _ in range(2):
        e.step_market(SLUG)
    _refused(capsys, why)
    nothing_left(e, v)


def test_loop_off_tick_refuses_never_rounds(bb, monkeypatch,  # noqa: F811
                                            capsys):
    """The loop priced on a 0.01 grid; the venue's fresh spec says 0.05:
    0.52 is refused as it stands, not moved to 0.50 or 0.55."""
    e, v = _first_pass(bb, monkeypatch)
    at, sp = v._spec[SLUG]
    seen = dict(sp)
    v._spec[SLUG] = (at, dict(sp, tick=D("0.05")))
    real = v.spec
    monkeypatch.setattr(v, "spec", lambda slug: (real(slug), dict(seen))[1])
    for _ in range(2):
        e.step_market(SLUG)
    ref = _refused(capsys, "price_off_tick")
    assert {r["px"] for r in ref} == {"0.52"}
    nothing_left(e, v)


def test_loop_below_minimum_refuses(bb, monkeypatch, capsys):  # noqa: F811
    e, v = _first_pass(bb, monkeypatch)
    at, sp = v._spec[SLUG]
    seen = dict(sp)
    v._spec[SLUG] = (at, dict(sp, min_qty=D("1")))
    real = v.spec
    monkeypatch.setattr(v, "spec", lambda slug: (real(slug), dict(seen))[1])
    e.step_market(SLUG)
    _refused(capsys, "qty_below_minimum")
    nothing_left(e, v)


def test_loop_batched_orders_refused_before_the_queue(bb, monkeypatch,  # noqa
                                                      capsys):
    e, v = _first_pass(bb, monkeypatch)
    from src import pmus_batch_orders as BO
    queued = []
    monkeypatch.setattr(BO, "queue", lambda *a, **k: queued.append(a))
    at, sp = v._spec[SLUG]
    v._spec[SLUG] = (at - 61.0, sp)
    v.defer = True
    e.step_market(SLUG)
    assert queued == []
    _refused(capsys, "spec_stale")
    nothing_left(e, v)


# ====================================================== combo RFQ maker
def test_combo_maker_default_is_not_live():
    assert CM.MODE != "live"
    src = open(CM.__file__).read()
    assert 'os.getenv("PMUS_COMBO_MAKER", "0")' in src


@pytest.mark.parametrize("mode", ["shadow", "0", "", "1", "true", "on",
                                  "yes", "enabled", "shadow_live"])
def test_combo_maker_cannot_post_unless_mode_is_exactly_live(mode):
    """Open gates, a quotable RFQ and an accepted quote awaiting last look:
    nothing is posted, confirmed or deleted in any mode but "live"."""
    api = TCM.Api(rfqs=[TCM.RFQ], accepted=[
        {"id": "q9", "rfqId": "rfq1", "state": "QUOTE_STATE_ACCEPTED"}])
    m, _ = TCM.maker(api, mode=mode, gate=None)
    assert m.live_ok() == "mode_%s" % mode
    sts = [m.pass_once() for _ in range(3)]
    assert api.posts == [] and api.puts == [] and api.deletes == []
    assert all(st["quoted"] == 0 and st["confirmed"] == 0 for st in sts)
    if mode == "shadow":
        assert sts[0]["shadow"] == 1
        assert any(k == "COMBO_MAKER_QUOTE" and kw["mode"] == "SHADOW"
                   for k, kw in api.logs)
    else:
        assert api.logs == []


def test_combo_maker_is_not_started_when_off(monkeypatch):
    monkeypatch.setattr(CM, "MODE", "0")
    assert M.start_combo_maker(object(), object()) is None


def test_combo_live_is_still_blocked_by_the_submission_lock(eng,  # noqa
                                                            monkeypatch):
    e, v = eng
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    if M.submission_locked():
        assert M.combo_maker_gates(e) == "submission_lock"
        api = TCM.Api(rfqs=[TCM.RFQ])
        m, _ = TCM.maker(api, mode="live", gate=M.combo_maker_gates(e))
        m.pass_once()
        assert api.posts == [] and api.puts == []


# ==================================================== PMUS_FAIR_QUARANTINE
T0 = 1_800_000_000.0


class Clock:
    t = T0

    def __call__(self):
        return self.t


def book(tok, bid, ask):
    return {"event_type": "book", "asset_id": tok,
            "bids": [{"price": str(bid), "size": "10"}],
            "asks": [{"price": str(ask), "size": "10"}]}


@pytest.fixture
def tt(eng, monkeypatch):  # noqa: F811
    """Best-bid simple favourite (the live profile: clip 0.20, min edge 0,
    conservative fair) over a REAL IntlGuard book. PMUS 0.47 / 0.52."""
    e, v = eng
    monkeypatch.setattr(M, "BEST_BID_MODE", True)
    monkeypatch.setattr(M, "BEST_BID_AS_USD", D("0"))
    monkeypatch.setattr(M, "BEST_BID_MIN_EDGE_USD", D("0"))
    monkeypatch.setattr(M, "LIVE_FAIR", False)
    monkeypatch.setattr(M, "MARKET_FAIR", False)
    monkeypatch.setattr(R, "QTY", D("3"))
    _simple(monkeypatch, edge="0", clip="0.2", min_qty="0.01", v=v,
            fresh=False, skip=False)
    ck = Clock()
    g = XV.IntlGuard(lambda p: {}, lambda p: {}, max_age_s=20.0)
    g.intl = XV.IntlBook(clock=ck)
    g.resolved[SLUG], g.resolved[SLUG2] = "TOK", "TOK2"
    g.track([SLUG, SLUG2])
    e.guard = g
    v.bid, v.ask = D("0.47"), D("0.52")
    return e, v, g, ck


def test_quarantine_default_off_and_exact_1():
    import os
    import subprocess
    import sys
    assert M.FAIR_QUARANTINE is False
    code = ("from src import pmus_sports_two_sided as M;"
            "print(M.FAIR_QUARANTINE, M.FAIR_QUARANTINE_CFG['max_spread'],"
            "M.FAIR_QUARANTINE_CFG['max_disagree'])")
    for raw, want in ((None, "False 0.1 0.15"), ("true", "False 0.1 0.15"),
                      ("1", "True 0.1 0.15")):
        env = {k: x for k, x in os.environ.items()
               if not k.startswith("PMUS_FAIR_QUARANTINE")}
        if raw is not None:
            env["PMUS_FAIR_QUARANTINE"] = raw
        out = subprocess.run([sys.executable, "-c", code], env=env,
                             capture_output=True, text=True, timeout=120)
        assert out.stdout.strip().splitlines()[-1] == want, out.stderr
    env = dict(os.environ, PMUS_FAIR_QUARANTINE_MAX_DISAGREE="junk",
               PMUS_FAIR_QUARANTINE_MAX_SPREAD="-1")
    out = subprocess.run([sys.executable, "-c", code], env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.stdout.strip().splitlines()[-1].endswith("0.1 0.15")


CFG = {"max_age_s": 20.0, "max_spread": 0.10, "max_disagree": 0.15,
       "reject_hold_s": 120.0, "hold_s": 60.0, "bbo_max_age_s": 30.0}
P22 = {"p": D("0.22"), "lo": D("0.22"), "hi": D("0.22"), "source": "intl"}
P50 = {"p": D("0.50"), "lo": D("0.49"), "hi": D("0.51"), "source": "intl"}


def _src(bid, ask, age=1.0, reject=None):
    return {"bid": bid, "ask": ask, "age_s": age, "reject": reject}


@pytest.mark.parametrize("prob, src, pmus, why", [
    (P50, _src(0.49, 0.51), (D("0.47"), D("0.52")), None),
    (P50, _src(0.49, 0.51), None, None),
    (P22, _src(0.01, 0.43), (D("0.47"), D("0.52")), "fq_source_wide_spread"),
    (P50, _src(0.49, 0.51, age=20.5), None, "fq_source_stale"),
    (P50, _src(0.49, 0.51, age=float("nan")), None, "fq_source_stale"),
    (P50, None, None, "fq_source_book_missing"),
    (P50, _src(None, 0.51), None, "fq_source_book_missing"),
    (P50, _src(0.51, 0.49), None, "fq_source_book_not_two_sided"),
    (P50, _src(0.49, 0.51, reject=(30.0, "wide_spread")), None,
     "fq_snapshot_rejected:wide_spread"),
    (P50, _src(0.49, 0.51, reject=(120.0, "wide_spread")), None, None),
    (P22, _src(0.21, 0.23), (D("0.47"), D("0.52")), "fq_disagrees_pmus_mid"),
    (dict(P22, source="live:kalshi"), None, (D("0.47"), D("0.52")),
     "fq_disagrees_pmus_mid"),
    (dict(P50, source="live:kalshi"), None, (D("0.47"), D("0.52")), None),
    (dict(P50, source="sportsbook:odds"), None, None, None),
    (P50, _src(0.49, 0.51), (D("0.52"), D("0.47")),
     "fq_pmus_book_unreadable"),
    ({"source": "intl"}, _src(0.49, 0.51), None, "fq_unreadable"),
    (dict(P50, p="x"), _src(0.49, 0.51), None, "fq_unreadable"),
    (dict(P50, p=D("1")), _src(0.49, 0.51), None, "fq_fair_unreadable")])
def test_quarantine_rule(prob, src, pmus, why):
    got = M.fair_quarantine_why(prob, src, pmus, CFG)
    assert got is None if why is None else got.startswith(why), got


def test_incident_reproduced_with_the_flag_off(tt, capsys):
    """7 Dec 16:05Z: a wide intl book (0.01 / 0.43, mid 0.22) fed by ws
    frames is a 'fresh' pregame fair; NO at 0.48 is admitted with net 0.30
    and a bid is sent."""
    e, v, g, ck = tt
    assert M.FAIR_QUARANTINE is False
    g.intl.ingest(book("TOK", 0.01, 0.43))
    e.step_market(SLUG)
    rs = rows(capsys)
    q = kinds(rs, "BEST_BID_QUOTE")[-1]
    assert q["source"] == "intl" and q["acq"]["fair_p"] == "0.22"
    assert q["admission"]["NO"]["ok"] is True
    assert D(q["admission"]["NO"]["net"]) == D("0.30")
    assert q["acq"]["simple"]["fresh_fair"] is False   # a SETTING, not age
    assert orders(rs) == [("NO", "0.48", "0.20", "rn1_open", None)]
    assert not kinds(rs, "FAIR_QUARANTINE")


def test_incident_quarantined_with_the_flag_on(tt, monkeypatch, capsys):
    e, v, g, ck = tt
    monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
    g.intl.ingest(book("TOK", 0.01, 0.43))
    for _ in range(3):
        e.step_market(SLUG)
    rs = rows(capsys)
    fq = kinds(rs, "FAIR_QUARANTINE")
    assert len(fq) == 1                       # logged once, not every pass
    assert fq[0]["slug"] == SLUG and fq[0]["source"] == "intl"
    assert fq[0]["why"].startswith("fq_source_wide_spread")
    assert fq[0]["pmus"] == ["0.47", "0.52"]
    q = kinds(rs, "BEST_BID_QUOTE")[-1]
    assert q["source"] is None and q["acq"]["fair_p"] is None
    assert not q["admission"]["NO"]["ok"]
    assert orders(rs) == []
    nothing_left(e, v)


def test_quarantine_is_per_market(tt, monkeypatch, capsys):
    """The same pass: SLUG's intl book is wide (quarantined); SLUG2's is
    tight, fresh and near the PMUS mid -- it quotes exactly as with the
    flag off."""
    e, v, g, ck = tt
    g.intl.ingest(book("TOK", 0.01, 0.43))
    g.intl.ingest(book("TOK2", 0.40, 0.41))        # YES fair 0.405
    e.b.m(SLUG2)
    e.step_market(SLUG2)
    off = orders(rows(capsys))
    assert off == [("NO", "0.48", "0.20", "rn1_open", None)]
    for o in v.orders.values():
        o["open"] = False
    v.orders.clear()
    e.b.d["markets"].pop(SLUG2)
    monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
    e.b.m(SLUG2)
    e.step_market(SLUG)
    e.step_market(SLUG2)
    rs = rows(capsys)
    assert orders(rs) == off
    assert [r["slug"] for r in kinds(rs, "ORDER")] == [SLUG2]
    assert [r["slug"] for r in kinds(rs, "FAIR_QUARANTINE")] == [SLUG]
    assert e.fair_quarantine_block(SLUG) and \
        e.fair_quarantine_block(SLUG2) is None


def test_tight_book_that_disagrees_with_the_pmus_mid(tt, monkeypatch,
                                                     capsys):
    """Wrong orientation / wrong event look like this: a tight, fresh intl
    book far from the executable PMUS mid."""
    e, v, g, ck = tt
    monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
    g.intl.ingest(book("TOK", 0.21, 0.23))
    e.step_market(SLUG)
    rs = rows(capsys)
    assert kinds(rs, "FAIR_QUARANTINE")[0]["why"].startswith(
        "fq_disagrees_pmus_mid")
    assert orders(rs) == []
    # the bound is configurable; a wider one admits it again (tightening
    # relative to flag-off only: never more than flag-off admits)
    monkeypatch.setitem(M.FAIR_QUARANTINE_CFG, "max_disagree", 0.30)
    monkeypatch.setitem(M.FAIR_QUARANTINE_CFG, "hold_s", 0.001)
    M.time.sleep(0.01)
    e.step_market(SLUG)
    assert orders(rows(capsys)) == [("NO", "0.48", "0.20", "rn1_open", None)]


def test_rejected_snapshot_quarantines_until_one_is_accepted(tt, monkeypatch,
                                                             capsys):
    """The ws top looks tight, but the REST snapshot of the same book was
    just refused by the validator (the real snapshot_once)."""
    e, v, g, ck = tt
    monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
    monkeypatch.setitem(M.FAIR_QUARANTINE_CFG, "hold_s", 0.001)
    g.intl.ingest(book("TOK", 0.44, 0.46))
    snap = {"bid": "0.30", "ask": "0.57"}

    def get(tok):
        return {"asset_id": tok, "timestamp": str(int(ck.t * 1000)),
                "bids": [{"price": snap["bid"], "size": "10"}],
                "asks": [{"price": snap["ask"], "size": "10"}]}
    g.snapshot_get = get
    ck.t += 6                                  # quiet: due for a snapshot
    g.snapshot_once()
    assert g._snap_rej_last["TOK"][1] == "wide_spread"
    g.intl.ingest({"event_type": "price_change", "asset_id": "TOK",
                   "price_changes": [{"asset_id": "TOK", "side": "BUY",
                                      "price": "0.44", "size": "11"}]})
    e.step_market(SLUG)
    rs = rows(capsys)
    assert kinds(rs, "FAIR_QUARANTINE")[0]["why"] == \
        "fq_snapshot_rejected:wide_spread"
    assert orders(rs) == []
    # an accepted snapshot clears the record; the market quotes again
    snap.update(bid="0.44", ask="0.46")
    ck.t += 7
    assert g.snapshot_once() >= 1
    assert "TOK" not in g._snap_rej_last
    M.time.sleep(0.01)
    e.step_market(SLUG)
    assert len(orders(rows(capsys))) == 1


def test_snapshot_reject_record_changes_nothing_in_the_guard(tt):
    """Record only: same stats, same book, same top as before."""
    e, v, g, ck = tt
    g.intl.ingest(book("TOK", 0.44, 0.46))
    before = dict(g.intl.top["TOK"])
    g.snapshot_get = lambda tok: {
        "asset_id": tok, "timestamp": str(int(ck.t * 1000)),
        "bids": [{"price": "0.30", "size": "1"}],
        "asks": [{"price": "0.57", "size": "1"}]}
    ck.t += 6
    assert g.snapshot_once() == 0
    assert g.intl.top["TOK"] == before
    assert g.stats["snap_reject_wide_spread"] == 2      # TOK and TOK2
    assert g.stats.get("snap_ok", 0) == 0
    assert {k: w for k, (_t, w) in g._snap_rej_last.items()} == {
        "TOK": "wide_spread", "TOK2": "wide_spread"}


def test_quarantined_market_refuses_new_exposure_at_place(tt, monkeypatch,
                                                          capsys):
    """Whatever lane asks: an opening / extension in a quarantined market
    is refused in Engine.place; a completion and a position-reducing SELL
    are not touched by it."""
    e, v, g, ck = tt
    monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
    g.intl.ingest(book("TOK", 0.01, 0.43))
    assert e.rn1_directional_prob(SLUG) is None
    capsys.readouterr()
    e.place(SLUG, "NO", D("0.48"), D("0.20"), "rn1_open")
    e.place(SLUG, "NO", D("0.48"), D("0.20"), "rn1_extend")
    rs = rows(capsys)
    ref = kinds(rs, "place_refused_fair_quarantine")
    assert [r["stage"] for r in ref] == ["rn1_open", "rn1_extend"]
    nothing_left(e, v)
    blocked = []
    monkeypatch.setattr(e, "fair_quarantine_block",
                        lambda slug: blocked.append(slug) or "x")
    mk = e.b.m(SLUG)
    mk["pos"]["YES"], mk["cost"]["YES"] = D("1"), D("0.47")
    e.place(SLUG, "NO", D("0.48"), D("1"), "two_sided_complete")
    assert blocked == []                      # never consulted
    assert not kinds(rows(capsys), "place_refused_fair_quarantine")
    # the other market is not held back
    e.place(SLUG2, "NO", D("0.48"), D("0.20"), "rn1_open")
    assert blocked == [SLUG2]


def test_quarantine_expires_without_a_new_failure(tt, monkeypatch):
    e, v, g, ck = tt
    monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
    monkeypatch.setitem(M.FAIR_QUARANTINE_CFG, "hold_s", 0.05)
    g.intl.ingest(book("TOK", 0.01, 0.43))
    assert e.rn1_directional_prob(SLUG) is None
    assert e.fair_quarantine_block(SLUG).startswith("fq_source_wide_spread")
    M.time.sleep(0.06)
    assert e.fair_quarantine_block(SLUG) is None


def test_flag_off_never_calls_the_check(tt, monkeypatch, capsys):
    e, v, g, ck = tt
    boom = lambda *a, **k: (_ for _ in ()).throw(AssertionError("called"))
    monkeypatch.setattr(e, "fair_quarantine_check", boom)
    monkeypatch.setattr(e, "fair_quarantine_block", boom)
    g.intl.ingest(book("TOK", 0.01, 0.43))
    e.step_market(SLUG)
    assert len(orders(rows(capsys))) == 1
    assert "_fq_bbo" not in e.__dict__ and "_fq" not in e.__dict__


def test_flag_on_can_only_remove_orders(tt, monkeypatch, capsys):
    """Tightening only: over a grid of intl books, the orders with the flag
    on are always a subset of the orders with it off."""
    e, v, g, ck = tt
    monkeypatch.setitem(M.FAIR_QUARANTINE_CFG, "hold_s", 0.0001)
    seen_drop = seen_keep = 0
    for bid, ask in ((0.01, 0.43), (0.21, 0.23), (0.40, 0.41), (0.49, 0.51),
                     (0.56, 0.58), (0.30, 0.45), (0.70, 0.72), (0.05, 0.95)):
        got = {}
        for flag in (False, True):
            monkeypatch.setattr(M, "FAIR_QUARANTINE", flag)
            v.orders.clear()
            e.b.d["markets"].pop(SLUG, None)
            e.__dict__.pop("_fq", None)
            e._fair_hist = {}
            e.b.m(SLUG)
            g.intl.ingest(book("TOK", bid, ask))
            e.step_market(SLUG)
            got[flag] = orders(rows(capsys))
        assert set(got[True]) <= set(got[False]), (bid, ask, got)
        seen_drop += got[True] != got[False]
        seen_keep += bool(got[True])
    assert seen_drop >= 2 and seen_keep >= 2
