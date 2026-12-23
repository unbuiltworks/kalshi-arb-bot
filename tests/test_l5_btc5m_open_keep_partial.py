"""OPENING PARTIAL-FILL QUEUE PRESERVATION (L5_BTC5M_OPEN_KEEP_PARTIAL, exact "ON"; default unset = nothing
changes). Offline.

After a PARTIAL fill of one opening leg the proposer sizes the light side to the gap and withholds the heavy
side; the set step used to withdraw BOTH resting opening orders and re-place the light one at gap size (back
of the queue). With the switch ON the two opening rows stay in place while filled + outstanding stay equal
across the sides and the ACTUAL outstanding set passes the unchanged subset-risk / reserve checks.

Pure rule tests at opening sizes 0.5 / 1 / 2 / 5 / 10 (sizes above what the production limits admit use
tests/test_l5_btc5m_size_aware.py's TEST-ONLY `scaled_limits`), then the production runner + executor on the
simulated venue with SCRIPTED fills. SIMULATED; mechanism only; nothing here changes a limit, a ceiling, a
permission or a taker term, and nothing is venue evidence."""
from __future__ import annotations

import functools
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_completion_payoff as P
from tests import test_l5_btc5m_size_aware as SA
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_ww_open_taker as T
from tests.btc5m_opening_trace import opening_trace

UP, DOWN = "UP", "DOWN"
KP = X.OPEN_KEEP_PARTIAL_ENV
SIZES = SA.SIZES
PROD = dict(WW.TWO_SIDED_LIMITS)
TAGGED = {X.OPEN_PAIR_OR_SKIP_ENV: "ON", X.OPEN_PAIR_PREVALIDATE_ENV: "ON"}


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    for k in SA.ENVS + (KP,):
        monkeypatch.delenv(k, raising=False)
    WW.set_size_arm(None)
    yield
    WW.set_size_arm(None)


# ------------------------------------------------------------------ switch
def test_switch_is_exact_on_and_default_off():
    assert not X.open_keep_partial_on({})
    for v in ("on", "YES", "1", "true", "ON1"):
        assert not X.open_keep_partial_on({KP: v})
    assert X.open_keep_partial_on({KP: "ON"})


# ------------------------------------------------------------------ pure rule
def row(side, qty, filled, px, **kw):
    return dict({"side": side, "qty": str(qty), "filled_qty": str(filled), "price": str(px),
                 "open_pair": ["a", "b"]}, **kw)


def risk(lim, qty, cost, seen=None):
    def fn(legs):
        if seen is not None:
            seen.append(list(legs))
        rk = WW.subset_risk(qty, cost, [(s, q, p, D("0")) for s, q, p in legs], lim)
        return rk["ok"], rk.get("breach")
    return fn


def case(q, frac="0.4", *, up_px="0.60", dn_px="0.30"):
    """UP opening leg filled `frac` of q, DOWN untouched: the proposer wants DOWN at its resting price for
    the gap only and does not want UP."""
    q, got = D(q), (D(q) * D(frac)).quantize(D("0.01"))
    mine = [("up", row(UP, q, got, up_px)), ("dn", row(DOWN, q, 0, dn_px))]
    want = [{"side": DOWN, "price": D(dn_px), "qty": got, "kind": "COMPLEMENT"}]
    qty, cost = {UP: got, DOWN: D("0")}, {UP: got * D(up_px), DOWN: D("0")}
    return mine, want, qty, cost, got


@pytest.mark.parametrize("q", SIZES)
def test_partial_heavy_fill_keeps_both_remainders_at_every_size(monkeypatch, q):
    lim, seen = SA.scaled_limits(q), []
    monkeypatch.setattr(WW, "TWO_SIDED_LIMITS", lim)          # TEST-ONLY larger limits
    mine, want, qty, cost, got = case(q)
    keep, tr = X.open_keep_partial(mine, want, qty, [], X.KP_RECOVERY, D(q), risk(lim, qty, cost, seen))
    #: the light row stands for the wanted leg (which is then NOT placed again); the heavy remainder stays
    assert keep == {"dn": want[0], "up": None} and tr["why"] == "OK"
    assert (D(tr["kept"][DOWN]), D(tr["kept"][UP])) == (D(q), D(q) - got)
    #: the re-check saw the ACTUAL remainders (light at its full resting size, not the gap)
    assert seen == [[(DOWN, D(q), D("0.30")), (UP, D(q) - got, D("0.60"))]]
    #: no overfill: filled + resting is exactly the opening quantity on both sides
    assert D(tr["totals"][UP]) == D(tr["totals"][DOWN]) == D(q)


@pytest.mark.parametrize("q", SIZES)
def test_a_risk_breach_keeps_nothing(q):
    mine, want, qty, cost, _ = case(q)
    #: the actual set judged against the PRODUCTION limits: only the 0.5 opening fits
    keep, tr = X.open_keep_partial(mine, want, qty, [], X.KP_RECOVERY, D(q), risk(PROD, qty, cost))
    if D(q) == D("0.5"):
        assert keep and tr["why"] == "OK"
    else:
        assert keep == {} and tr["why"] == "RISK_RECHECK_REFUSED" and tr["risk"]
    keep, tr = X.open_keep_partial(mine, want, qty, [], X.KP_RECOVERY, D(q),
                                   lambda legs: (False, {"why": "RESERVE"}))
    assert keep == {} and tr["risk"] == {"why": "RESERVE"}


def test_everything_else_is_the_unchanged_behaviour(monkeypatch):
    lim = SA.scaled_limits("1")
    monkeypatch.setattr(WW, "TWO_SIDED_LIMITS", lim)          # TEST-ONLY larger limits
    mine, want, qty, cost, got = case("1")
    ok = risk(lim, qty, cost)

    def go(mine=mine, want=want, qty=qty, pend=(), state=X.KP_RECOVERY, intended=D("1")):
        return X.open_keep_partial(mine, want, qty, list(pend), state, intended, ok)
    assert go()[1]["why"] == "OK"
    #: not in the opening any more / no opening pair at all: silent
    assert go(state=MH.ST_ACCUM) == ({}, None) and go(state=None) == ({}, None)
    untagged = [(c, {k: v for k, v in r.items() if k != "open_pair"}) for c, r in mine]
    assert go(mine=untagged) == ({}, None)
    #: balanced (flat opening, equal partials): the set step's own exact-size rule applies
    assert go(qty={UP: D("0"), DOWN: D("0")}, state=X.KP_OPENING) == ({}, {"state": "OPENING", "why": "NO_GAP"})
    #: the proposer re-prices the light leg: both are withdrawn as before
    assert go(want=[dict(want[0], price=D("0.32"))])[1]["why"] == "LIGHT_NOT_WANTED_AT_RESTING_PRICE"
    assert go(want=[])[1]["why"] == "LIGHT_NOT_WANTED_AT_RESTING_PRICE"
    #: the heavy side is itself wanted (established accumulation quoting): not this rule's case
    assert go(want=want + [{"side": UP, "price": D("0.59"), "qty": D("0.5")}])[1]["why"] == "HEAVY_SIDE_WANTED"
    #: a withdrawal already in flight, or the heavy remainder gone: an oversize light leg is NOT kept alone
    cr = [(c, dict(r, cancel_requested=True) if c == "up" else r) for c, r in mine]
    assert go(mine=cr) == ({}, dict(go(mine=cr)[1], why="NOT_ONE_OPENING_ROW_PER_SIDE"))
    assert go(mine=mine[1:])[0] == {}
    #: filled + outstanding differ across the sides (another order of ours counts)
    assert go(pend=[(UP, D("0.10"), D("0.55"), D("0"))])[1]["why"] == "TOTALS_UNEQUAL"
    short = [("up", row(UP, "1", got, "0.60")), ("dn", row(DOWN, "0.80", 0, "0.30"))]
    assert go(mine=short)[1]["why"] == "TOTALS_UNEQUAL"
    #: never beyond the quantity the opening was placed with
    assert go(intended=D("0.99"))[1]["why"] == "ABOVE_OPENING_QTY"
    assert go(intended=None)[1]["why"] == "ABOVE_OPENING_QTY"
    #: an error keeps nothing
    assert X.open_keep_partial(mine, want, qty, [], X.KP_RECOVERY, D("1"), None)[0] == {}


# ------------------------------------------------------------------ production runner + executor, scripted fills
class Lane:
    """The size-aware seed lane of tests/test_l5_btc5m_ww_open_taker.py (production runner + executor on the
    simulated venue) on a FLAT book (UP 0.64 / 0.66), the opening placed by the pre-validated pair path (so
    its rows carry `open_pair`), with SCRIPTED fills only: script = [(t, side, fraction of the admitted
    opening quantity, cumulative on that side's resting order)]. A marketable limit fills at its limit."""

    def __init__(self, tmp_path, mp, script, *, q="1", keep="ON", taker=False, tagged=True, extra=None):
        e = {MH.ENV: "", MH.FALLBACK_ENV: "", WW.OPEN_QTY_ENV: q, WW.SIZE_ALL_LIMITS_ENV: SA.ALL80}
        e.update(TAGGED if tagged else {k_: "" for k_ in TAGGED})
        if taker:
            e.update(T.terms("1.15", "0.08"))
        if keep is not None:
            e[KP] = keep
        e.update(extra or {})
        mp.setattr(F.PKG, "build", functools.partial(T._BUILD, maker_hybrid=True, mh_fallback=True))
        mp.setitem(P.FX["incidents"], "flat", {"steps": [[0, "0.64", "0.66", "0.63"]], "fills": []})
        self.sim = sim = P.IncidentSim(tmp_path, mp, "flat", e)
        sim.ex._ev_waiver_fn = lambda **k: {"ok": True}
        self.script, self.done, self.max_inv, self.max_tot = list(script), set(), {UP: D(0), DOWN: D(0)}, D(0)
        sim.session.book_fn = self._book
        orig = sim.ex.step

        def step(**kw):
            rep = orig(**kw)
            inv = sim.ex.inventory(F.M0)
            for s_ in (UP, DOWN):
                rest = sum((D(str(r["qty"])) - D(str(r.get("filled_qty") or "0"))
                            for r in sim.ex._ledger["orders"].values()
                            if r.get("market") == F.M0 and r.get("side") == s_ and r.get("state") in X.OPEN
                            and r.get("open_pair")), D(0))
                self.max_inv[s_] = max(self.max_inv[s_], D(str(inv[s_]["qty"])))
                if rest:
                    self.max_tot = max(self.max_tot, D(str(inv[s_]["qty"])) + rest)
            assert len(sim.ex.live_orders()) <= sim.ex.max_live_orders
            return rep
        sim.ex.step = step

    def _book(self, market):
        v, t = self.sim.venue, self.sim._t()
        for i, (ft, side, frac) in enumerate(self.script):
            if i in self.done or t < ft:
                continue
            for oid, it in v.by_oid.items():
                if it["side"] == side and oid not in v.full and oid not in v.retired:
                    v.fill(oid, (D(str(it["qty"])) * D(frac)).quantize(D("0.01")))
                    self.done.add(i)
                    break
        return self.sim._path(t)

    def run(self):
        self.sim.session.run()
        self.ev = [tuple(e) for e in self.sim.ev]
        self.a = D(self.ev[0][4])                              # the admitted opening quantity
        return self

    def until(self, t):
        return [e for e in self.ev if e[1] <= t]

    def cancels(self, t=10 ** 6):
        return [e for e in self.until(t) if e[0] == "CANCEL"]

    def sends(self, t=10 ** 6):
        return [e for e in self.until(t) if e[0] == "SEND"]

    def inv(self):
        i = self.sim.ex.inventory(F.M0)
        return {s_: D(str(i[s_]["qty"])) for s_ in (UP, DOWN)}

    def kp(self):
        return [(s_.get("t_in_window_s"), s_["open_keep_partial"])
                for s_ in self.sim.steps() if s_.get("open_keep_partial")]


def lane(tmp_path, mp, script, **kw):
    with mp.context() as m:
        return Lane(tmp_path, m, script, **kw).run()


ONE_PARTIAL = [(10, UP, "0.4")]
COMPLETE = [(10, UP, "0.4"), (20, DOWN, "1"), (30, UP, "1")]
REPEATED = [(10, UP, "0.2"), (15, UP, "0.4"), (20, DOWN, "0.7"), (30, UP, "1"), (35, DOWN, "1")]
RETAIN = [(10, UP, "0.2"), (15, UP, "0.4"), (20, DOWN, "0.7"), (30, UP, "0.8")]


@pytest.mark.parametrize("q", SIZES)
def test_partial_heavy_fill_produces_no_cancels_SIMULATED(tmp_path, monkeypatch, q):
    off = lane(tmp_path / "off", monkeypatch, ONE_PARTIAL, q=q, keep=None)
    on = lane(tmp_path / "on", monkeypatch, ONE_PARTIAL, q=q)
    a = on.a
    assert a == off.a == min(D(q), D("1.0"))                  # what the 0.80 limits admit of the request
    #: OFF (the finding): both resting opening orders are withdrawn on the partial fill and the light leg
    #: is re-placed at gap size, at the back of the queue
    gap = (a * D("0.4")).quantize(D("0.01"))
    assert sorted(e[2] for e in off.cancels(10)) == [DOWN, UP]
    assert [(e[2], D(e[4])) for e in off.sends(20)[2:]] == [(DOWN, gap)]
    #: ON: nothing is cancelled and nothing is re-placed; both opening orders keep their place
    assert on.cancels(40) == [] and len(on.sends(40)) == 2
    why = [k["why"] for t_, k in on.kp() if 10 <= float(t_) <= 40]
    assert why and set(why) == {"OK"}
    k0 = [k for t_, k in on.kp() if k["why"] == "OK"][0]
    assert (k0["state"], k0["heavy"], k0["light"]) == ("OPENING_RECOVERY", UP, DOWN)
    assert (D(k0["kept"][DOWN]), D(k0["kept"][UP]), D(k0["gap"])) == (a, a - gap, gap)
    assert on.max_tot == a and max(on.max_inv.values()) <= a


@pytest.mark.parametrize("q", SIZES)
def test_later_fills_complete_the_pair_with_the_two_original_orders_SIMULATED(tmp_path, monkeypatch, q):
    on = lane(tmp_path / "on", monkeypatch, COMPLETE, q=q)
    a = on.a
    #: the opening completes from the two ORIGINAL orders: no cancel, no third order, exactly a per side
    assert on.cancels(30) == [] and len(on.sends(29)) == 2
    assert on.max_tot == a                                    # filled + resting never above the opening
    opening = [r for r in on.sim.ex._ledger["orders"].values() if r.get("open_pair")]
    assert sorted((r["side"], D(str(r["filled_qty"]))) for r in opening) == [(DOWN, a), (UP, a)]
    off = lane(tmp_path / "off", monkeypatch, COMPLETE, q=q, keep=None)
    #: (OFF: the same fills arrive at orders that were withdrawn; the opening is not completed by them)
    assert off.cancels(10) and min(off.inv().values()) < a


@pytest.mark.parametrize("q", SIZES)
def test_repeated_partial_fills_on_both_sides_SIMULATED(tmp_path, monkeypatch, q):
    on = lane(tmp_path, monkeypatch, REPEATED, q=q)
    a = on.a
    assert on.cancels(35) == [] and len(on.sends(34)) == 2
    seq = [(k["heavy"], k["why"]) for t_, k in on.kp() if k["why"] != "NO_GAP" and float(t_) <= 35]
    #: the heavy side changes (UP, then DOWN once it has filled more); kept through every one
    #: (once the heavy side has no remainder left the set step's own exact-size rule keeps the light leg)
    assert {h for h, _ in seq} == {UP, DOWN}
    assert {w for _, w in seq} == {"OK", "NOT_ONE_OPENING_ROW_PER_SIDE"}
    assert [w for _, w in seq][:4] == ["OK"] * 4
    assert on.max_tot == a and max(on.max_inv[s_] for s_ in (UP, DOWN)) >= a
    opening = [r for r in on.sim.ex._ledger["orders"].values() if r.get("open_pair")]
    assert sorted((r["side"], D(str(r["filled_qty"]))) for r in opening) == [(DOWN, a), (UP, a)]


@pytest.mark.parametrize("q", ["0.5", "1"])
def test_profit_retention_reserve_still_withdraws_the_remainders_SIMULATED(tmp_path, monkeypatch, q):
    """0.7 of the opening is matched at 0.60 + 0.30 (profit locked) and UP is 0.1 ahead with 0.2 still
    resting: the heavy remainder filling alone would spend the retained profit, so the UNCHANGED reserve
    refuses the actual set and both remainders are withdrawn by exact id; the light side is re-proposed at
    the gap, exactly the behaviour without the switch from that point."""
    on = lane(tmp_path, monkeypatch, RETAIN, q=q)
    a = on.a
    assert on.cancels(29) == []
    k = dict((float(t_), k_) for t_, k_ in on.kp())
    assert k[20.0]["why"] == k[25.0]["why"] == "OK"
    assert k[30.0]["why"] == "RISK_RECHECK_REFUSED" and k[30.0]["risk"] == {"why": "RESERVE"}
    assert sorted(e[2] for e in on.cancels(30)) == [DOWN, UP]
    nxt = [e for e in on.sends(40) if e[1] > 30][0]
    assert (nxt[2], D(nxt[4])) == (DOWN, (a * D("0.1")).quantize(D("0.01")))
    assert on.max_tot == a


def test_a_risk_breach_still_cancels_exactly_as_with_the_switch_off_SIMULATED(tmp_path, monkeypatch):
    off = lane(tmp_path / "off", monkeypatch, ONE_PARTIAL, keep=None)
    with monkeypatch.context() as m:
        ln = Lane(tmp_path / "on", m, ONE_PARTIAL)
        real = ln.sim.ex._winwin_reserve_ok

        def reserve(st_, pending, *a, **k):
            #: the reserve refuses the ACTUAL set (the one that still holds the heavy remainder) only
            if st_["qty"][UP] > 0 and any(p_[0] == UP for p_ in pending):
                return False
            return real(st_, pending, *a, **k)
        ln.sim.ex._winwin_reserve_ok = reserve
        ln.run()
    assert opening_trace(ln.sim.ev) == opening_trace(off.sim.ev)
    assert ln.inv() == off.inv()
    k = [k_ for _t, k_ in ln.kp() if k_["why"] != "NO_GAP"]
    assert k and k[0]["why"] == "RISK_RECHECK_REFUSED" and k[0]["risk"] == {"why": "RESERVE"}
    with monkeypatch.context() as m:
        ln2 = Lane(tmp_path / "on2", m, ONE_PARTIAL)
        real2 = WW.subset_risk

        def subset(qty, cost, orders, limits, *a, **k):
            rk = real2(qty, cost, orders, limits, *a, **k)
            if qty[UP] > 0 and any(o[0] == UP for o in orders):
                rk = dict(rk, ok=False, breach=["UNMATCHED"])
            return rk
        m.setattr(WW, "subset_risk", subset)
        ln2.run()
    assert opening_trace(ln2.sim.ev) == opening_trace(off.sim.ev)
    k = [k_ for _t, k_ in ln2.kp() if k_["why"] != "NO_GAP"]
    assert k[0]["risk"] == {"why": "SUBSET_RISK", "breach": ["UNMATCHED"]}


@pytest.mark.parametrize("q", SIZES)
@pytest.mark.parametrize("script,frac", [(ONE_PARTIAL, "0.4"), ([(10, UP, "0.4"), (25, UP, "0.7")], "0.7")])
def test_recovery_withdraws_both_and_sizes_to_the_true_gap_SIMULATED(tmp_path, monkeypatch, q, script, frac):
    on = lane(tmp_path / "on", monkeypatch, script, q=q, taker=True)
    a = on.a
    gap = (a * D(frac)).quantize(D("0.01"))
    tk = [e for e in on.ev if e[0] == "SEND" and e[5] is False]
    #: ONE crossing, for exactly the gap as it stands when it is sent (a later heavy fill re-sizes it)
    assert [(e[2], D(e[4])) for e in tk] == [(DOWN, gap)]
    i = on.ev.index(tk[0])
    #: nothing was cancelled before the recovery; then BOTH opening orders are withdrawn, light and heavy
    #: remainder, before the crossing is sent
    assert [e[0] for e in on.ev[:i]] == ["SEND", "SEND", "CANCEL", "CANCEL"]
    assert sorted((e[2], D(e[4])) for e in on.ev[2:i]) == [(DOWN, a), (UP, a)]
    assert on.inv() == {UP: gap, DOWN: gap}
    fb = [f_ for f_ in T.fb(on.sim) if f_.get("attempt")]
    assert len(fb) == 1 and fb[0]["outcome"] == "FILLED"
    assert set(fb[0]["light_cancel"].values()) == {"CONFIRMED_TERMINAL"} and len(fb[0]["light_cancel"]) == 2
    #: the taker terms are what was configured: pair cap 1.15, allowance $0.08, one order
    with monkeypatch.context() as m:
        for k_, v_ in T.terms("1.15", "0.08").items():
            m.setenv(k_, v_)
        m.setenv(MH.ENV, "")
        m.setenv(KP, "ON")
        c = X.ww_open_taker_cfg()
        assert (c["open_recovery_pair_cap"], c["open_recovery_max_loss_usd"]) == (D("1.15"), D("0.08"))
    #: OFF crosses at the same time and price (only the size of what it had already lost differs)
    off = lane(tmp_path / "off", monkeypatch, script, q=q, keep=None, taker=True)
    otk = [e for e in off.ev if e[0] == "SEND" and e[5] is False]
    assert len(otk) == 1 and (otk[0][1], otk[0][3]) == (tk[0][1], tk[0][3])
    assert D(otk[0][4]) <= gap


def test_a_refused_crossing_withdraws_nothing_SIMULATED(tmp_path, monkeypatch):
    #: 0.60 + 0.37 is above a 0.90 pair cap: no crossing, and the resting opening orders are NOT withdrawn
    #: for a crossing that is not sent
    on = lane(tmp_path, monkeypatch, ONE_PARTIAL, taker=True, extra=T.terms("0.90", "0.08"))
    assert [e for e in on.ev if e[0] == "SEND" and e[5] is False] == []
    assert on.cancels(40) == []
    assert any(str(f_.get("outcome")).startswith("NO_CROSS") for f_ in T.fb(on.sim))


# ------------------------------------------------------------------ switch off / inert
@pytest.mark.parametrize("script", [ONE_PARTIAL, COMPLETE, REPEATED])
def test_switch_unset_or_not_exactly_on_changes_nothing_SIMULATED(tmp_path, monkeypatch, script):
    base = lane(tmp_path / "unset", monkeypatch, script, keep=None, taker=True)
    assert base.kp() == []
    for i, v in enumerate(("", "on", "YES", "1")):
        ln = lane(tmp_path / str(i), monkeypatch, script, keep=v, taker=True)
        assert ln.ev == base.ev and ln.inv() == base.inv() and ln.kp() == []
        assert SI_strip(ln) == SI_strip(base)


def SI_strip(ln):
    return [{k: v for k, v in s.items() if k != "client_order_id"} for s in ln.sim.venue.sent]


def test_switch_on_is_inert_without_a_tagged_opening_pair_SIMULATED(tmp_path, monkeypatch):
    #: the opening placed by the ordinary path (no `open_pair` rows): ON sends and cancels exactly what
    #: OFF does
    off = lane(tmp_path / "off", monkeypatch, REPEATED, keep=None, tagged=False, taker=True)
    on = lane(tmp_path / "on", monkeypatch, REPEATED, tagged=False, taker=True)
    assert on.ev == off.ev and SI_strip(on) == SI_strip(off) and on.kp() == []


@pytest.mark.parametrize("path,settle", [(F.oscillating, "1"), (F.one_way, "0")])
def test_switch_on_whole_window_stays_inside_the_limits_SIMULATED(tmp_path, monkeypatch, path, settle):
    #: tests/test_l5_btc5m_size_aware.py's real lane (C6 engine, behaviour probe, accumulation arm), tagged
    #: opening, the switch ON: every per-step bound of that test still holds
    sim = SA._sim(tmp_path, monkeypatch, path, q="1", all80=True, settle_px=settle,
                  extra=dict(TAGGED, **{KP: "ON"}))
    seen = SA._watch(sim, loss_cap=D("0.80"))
    rep = sim.session.run()
    assert seen["n"] > 10 and seen["live"] <= 2
    assert D(str(rep["settlement"]["settlement_pnl"])) >= -D("0.80")
    assert WW.TWO_SIDED_LIMITS == PROD
