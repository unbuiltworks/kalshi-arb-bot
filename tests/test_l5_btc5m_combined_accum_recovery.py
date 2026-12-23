"""Combined pre-pair accumulation + opening taker recovery (research flag, default OFF).

SIMULATED venue only, through the production session path. Fills are the `through` model on scripted
top-of-book rows: every payoff below is MODELED settlement arithmetic, not realized profit and not fill
evidence. No reward or rebate is credited anywhere.

Sequence under test: simultaneous maker opening -> one leg fills -> controlled same-side maker adds while
the recovery is idle -> recovery withdraws EVERY resting order by exact id -> crosses once, only after all
are venue-confirmed terminal, for the gap re-read from confirmed quantities -> adds stay frozen.
"""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_benchmark_windows as B
from tests import test_l5_btc5m_integrated_accumulation as A
from tests import test_l5_btc5m_integrated_prod as IP
from tests import test_l5_btc5m_prepair_accum as PP
from tests.btc5m_opening_trace import opening_trace
from tests.test_l5_btc5m_first_fill_trace import F_WAKE
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

UP, DOWN = "UP", "DOWN"
TAKER, PREPAIR, COMB = X.WW_OPEN_TAKER_ENV, "L5_BTC5M_WW_PREPAIR_ACCUM", X.WW_COMBINED_ENV
RECOVERY = dict(PP.ENV, **{PREPAIR: "OFF", TAKER: "ON"})
PREPAIR_ONLY = dict(PP.ENV)
ON = dict(PP.ENV, **{TAKER: "ON", COMB: "ON"})
#: UP opens at .45, falls (adds fill at .19 then rest at .10), then reverses / keeps falling
REV = PP.ROWS + [(65., ".55", ".56"), (95., ".70", ".71")]
NOREV = PP.ROWS + [(65., ".08", ".09"), (95., ".02", ".03")]
#: the add at .19 never fills (UP bottoms at .25) so the confirmed gap is exactly the opening size
SHALLOW = [(0., ".50", ".51"), (12., ".25", ".26"), (65., ".55", ".56"), (95., ".70", ".71")]


def run(tmp_path, mp, rows=REV, env=ON, rec=None, extra=None, after=None, **kw):
    def setup(sim):
        if extra:
            extra(sim)
        A.recorder(sim, **(rec or {}))
        if after:
            after(sim)
    return IP.prod_run(tmp_path, mp, rows, env, setup=setup, **kw)


def pay(sim):
    return A.payoffs(sim.inv, sim.ex.fees_paid(IP.F.M0))


def sends(sim):
    return [e for e in sim.ev if e[0] == "SEND"]


def gates(sim):
    return [(s["t_in_window_s"], (s.get("winwin_set") or {}).get("combined_adds"),
             (s.get("winwin_set") or {}).get("prepair") or {}) for s in IP.steps(sim)]


def check(sim, takers=1):
    """Binds in every combined run."""
    IP.invariants(sim, takers=takers)          # <=2 live, reservation before POST, taker only after confirmed
    tk = [e for e in sends(sim) if e[5] is False]
    assert len(tk) <= 1
    rows = sim.ex._ledger["orders"].values()
    owned = {r.get("venue_order_id") for r in rows}
    assert all(oid in owned for oid, _ in sim.venue.cancelled)          # exact ids only
    #: an add is only ever admitted in a step whose recovery was idle
    for _t, gate, pp in gates(sim):
        if pp.get("admitted"):
            assert gate and gate["ok"] is True, (_t, gate, pp)
    if tk:
        t_tk, light = tk[0][1], tk[0][2]
        heavy = UP if light == DOWN else DOWN
        t_wd = min(e[1] for e in sim.ev if e[0] == "CANCEL" and e[1] <= t_tk and e[1] > 60)
        #: FROZEN: no heavy-side maker between the first withdrawal and the crossing, no pre-pair add after
        assert [e for e in sends(sim) if e[2] == heavy and e[5] is True and t_wd <= e[1] <= t_tk] == []
        assert [g for g in gates(sim) if g[0] >= t_tk and g[2].get("admitted")] == []
        assert [g for g in gates(sim) if g[0] >= t_tk and g[1] and g[1]["ok"]] == []
        for r in rows:
            if r["reason"] == X.TAKER_OPEN_COMPLETE_REASON:
                assert r["post_only"] is not True
    return tk


def test_reversal_trace_and_modeled_payoffs(tmp_path, monkeypatch):
    """MODELED comparison against recovery alone (zero and flat simulated fees), both outcome payoffs."""
    out = {}
    for fee in (None, D("0.01")):
        for name, env in (("recovery", RECOVERY), ("prepair", PREPAIR_ONLY), ("combined", ON)):
            sim = run(tmp_path, monkeypatch, env=env, rec={"fee": fee})
            out[name, fee] = sim
            print(name, "fee", fee, [e for e in sim.ev if e[1] < 270], {k: str(v) for k, v in pay(sim).items()})
    sim = out["combined", None]
    tk, = check(sim)
    #: adds (maker, heavy side) BEFORE the recovery; both resting orders withdrawn; one crossing for 0.62
    assert sim.ev[:7] == [["SEND", 0.0, UP, "0.45", "0.50", True], ["SEND", 0.0, DOWN, "0.44", "0.50", True],
                          ["SEND", 15.0, UP, "0.19", "0.12", True], ["SEND", 35.0, UP, "0.1", "0.12", True],
                          ["CANCEL", 65.0, DOWN, "0.44", "0.50"], ["CANCEL", 65.0, UP, "0.1", "0.12"],
                          ["SEND", 65.0, DOWN, "0.46", "0.62", False]]
    row = next(r for r in sim.trace if any(s.get("post_only") is not True for s in r["sent"]))
    assert row["vq"][UP] == row["vq"][DOWN] == D("0.62")       # balanced on the venue's own book
    fbs = dict(IP.fb(sim))
    assert fbs[65.0]["outcome"] == "FILLED" and fbs[65.0]["combined"]["gap"] == "0.62"
    assert len(fbs[65.0]["combined"]["withdraw"]) == 2
    assert set(fbs[65.0]["light_cancel"].values()) == {"CONFIRMED_TERMINAL"}
    assert D(fbs[65.0]["plan"]["pair_cap"]) == D("1.15")
    #: recovery alone crosses 0.50 at the same price; standalone runs are untouched by the new flag
    assert [(e[3], e[4]) for e in sends(out["recovery", None]) if e[5] is False] == [("0.46", "0.50")]
    assert [e for e in sends(out["prepair", None]) if e[5] is False] == []
    c, r = pay(sim), pay(out["recovery", None])
    assert c == {UP: D("0.0465"), DOWN: D("0.1465")} and r == {UP: D("0.0260"), DOWN: D("0.0760")}
    #: a flat simulated 0.01 per filled order (NOT the venue schedule) reverses the UP comparison: the
    #: combined run pays for more fills. The modeled advantage is not robust to fees.
    cf, rf = pay(out["combined", D("0.01")]), pay(out["recovery", D("0.01")])
    assert cf == {UP: D("0.0197"), DOWN: D("0.0897")} and rf == {UP: D("0.0250"), DOWN: D("0.0250")}
    assert min(cf.values()) > 0 and cf[UP] < rf[UP]


def test_no_reversal_never_crosses_and_adds_downside(tmp_path, monkeypatch):
    """The adverse path: the light side runs away above the cap, so nothing crosses and the adds are pure
    extra exposure. MODELED: the combined worst case is WORSE than recovery alone, bounded by the budget."""
    sim, rec, pp = (run(tmp_path, monkeypatch, NOREV, env) for env in (ON, RECOVERY, PREPAIR_ONLY))
    assert check(sim, takers=0) == []
    assert sim.ev == pp.ev                                   # exactly the standalone pre-pair orders
    assert pay(sim)[DOWN] == D("-0.2598") < pay(rec)[DOWN] == D("-0.2250")
    assert D(str(sim.inv[UP]["cost"])) <= D(PP.ENV.get("L5_BTC5M_WW_OPEN_WORSTCASE_USD", "0.285")) + D("0.04")
    assert {w.split(":")[0] for _t, w in IP.outcomes(sim)} <= {"NO_CROSS", "WAITING_MAKER", "PAST_DEADLINE",
                                                              "HANDED_OVER"}
    #: once the recovery is past its deadline the gate is closed
    assert [g for g in gates(sim) if g[0] > 215 and g[1] and g[1]["ok"]] == []


@pytest.mark.parametrize("env", [
    dict(ON, **{PREPAIR: "OFF"}), dict(ON, **{TAKER: "OFF"}),
    dict(ON, **{COMB: "OFF"}), dict(ON, **{COMB: "on"}), dict(ON, **{COMB: "1"}), dict(ON, **{COMB: ""})])
def test_flag_alone_changes_no_order(tmp_path, monkeypatch, env):
    """Default OFF; needs BOTH standalone switches; anything but the exact value ON is off. With it off the
    existing exclusion stands (the recovery switch suppresses pre-pair adds)."""
    base = {k: v for k, v in env.items() if k != COMB}
    for rows in (REV, NOREV):
        a, b = run(tmp_path, monkeypatch, rows, env), run(tmp_path, monkeypatch, rows, base)
        assert a.ev == b.ev and a.inv == b.inv
        assert all(g[1] is None or g[1]["ok"] is False for g in gates(a))
        if env[TAKER] == "ON":
            assert [g for g in gates(a) if g[2].get("admitted")] == []
    assert X.ww_combined_on(env) is False and X.ww_combined_on(ON) is True and X.ww_combined_on({}) is False


@pytest.mark.parametrize("lag", [0, 3])
def test_partial_fill_during_cancel_shrinks_the_crossing(tmp_path, monkeypatch, lag):
    """The light maker fills as it is cancelled: the crossing is sized from the re-read confirmed
    quantities (0.62 - 0.50), never from the pre-cancel plan."""
    sim = run(tmp_path, monkeypatch, rec={"race_after": 60.}, cancel_lag=lag)
    assert sim.race and sim.race[0][2] == DOWN
    tk, = [e for e in sends(sim) if e[5] is False]
    assert tk[4] == "0.12" and tk[1] == (75.0 if lag else 65.0)
    assert sim.unconfirmed_cross == [] and sim.open_dupes == [] and sim.live_max[0] <= 2
    assert len(IP.W.takers(sim)) == 1
    if lag:
        assert [w for t, w in IP.outcomes(sim) if 65 <= t < 75] == ["CANCEL_PENDING", "CANCEL_PENDING"]
        assert [e for e in sends(sim) if 65 <= e[1] < 75] == []          # frozen while a cancel is in flight
    else:
        check(sim)


def test_partial_fill_of_an_add_is_counted(tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, rec={"partial": (22., UP, ".02")})
    tk, = check(sim)
    assert sim.partial and tk[4] == "0.64"                   # 0.50 + .02 + 0.12 confirmed, nothing assumed


def test_a_cancel_that_never_confirms_never_crosses(tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, cancel_lag=10 ** 6)
    assert IP.W.takers(sim) == [] and sim.unconfirmed_cross == [] and sim.live_max[0] <= 2
    assert [e for e in sends(sim) if e[1] >= 65] == []       # nothing at all is sent once withdrawal began
    assert "CANCEL_PENDING" in [w for _t, w in IP.outcomes(sim)]


@pytest.mark.parametrize("how", ["race", "fill"])
def test_no_remaining_gap_sends_no_taker(tmp_path, monkeypatch, how):
    kw = {"rec": {"race_after": 60.}} if how == "race" else {"fill_at": [(64., DOWN)]}
    sim = run(tmp_path, monkeypatch, SHALLOW, **kw)
    assert check(sim, takers=0) == []
    assert ["CANCEL", 65.0, UP, "0.19", "0.12"] in sim.ev    # the unfilled add is withdrawn, not left working
    assert [g for g in gates(sim) if g[0] >= 65 and g[2].get("admitted")] == []
    assert min(pay(sim).values()) > 0


def test_a_rejected_add_is_not_inventory(tmp_path, monkeypatch):
    def extra(sim):
        v = sim.venue
        send, read = v.submit, v.order
        sim.blocked = set()

        def submit(intent):
            ack = send(intent)
            if intent.get("post_only") is True and intent["side"] == UP and sim._t() > 1 and not sim.blocked:
                sim.blocked.add(ack["order_id"])
                v.retired.add(ack["order_id"])
            return ack

        def order(oid):
            row = read(oid)
            return dict(row, state="ORDER_STATE_REJECTED", leavesQuantity="0") if oid in sim.blocked else row
        v.submit, v.order = submit, order
    sim = run(tmp_path, monkeypatch, extra=extra)
    tk, = check(sim)
    (oid,) = sim.blocked
    row = sim.ex._ledger["orders"][sim.venue.by_oid[oid]["client_order_id"]]
    assert row["state"] == "CANCELLED" and row["venue_state"] == "ORDER_STATE_REJECTED"
    assert D(str(sim.venue.cum[oid])) == 0 and tk[4] == "0.62"          # the gap is confirmed fills only


def test_a_taker_that_does_not_fill_is_never_repeated_and_adds_stay_frozen(tmp_path, monkeypatch):
    def extra(sim):
        v, rf = sim.venue, sim.venue.fill

        def fill(oid, q=None):
            if v.by_oid[oid].get("post_only") is True:
                return rf(oid, q)
        v.fill = fill
    sim = run(tmp_path, monkeypatch, extra=extra)
    assert len(IP.W.takers(sim)) == 1 and sim.live_max[0] <= 2 and sim.unconfirmed_cross == []
    t_tk = next(e[1] for e in sends(sim) if e[5] is False)
    assert [g for g in gates(sim) if g[0] >= t_tk and (g[2].get("admitted") or (g[1] and g[1]["ok"]))] == []
    why = [g[1]["why"] for g in gates(sim) if g[0] > t_tk and g[1]]
    assert why and all(w.startswith("RECOVERY_NOT_IDLE") or w == "RECOVERY_ORDER_ON_RECORD" for w in why)


@pytest.mark.parametrize("which,reach", [("add", False), ("taker", True)])
def test_an_uncertain_order_fails_closed(tmp_path, monkeypatch, which, reach):
    """A POST whose fate is unknown: no further add, no crossing, nothing new is sent."""
    def extra(sim):
        v, send = sim.venue, sim.venue.submit
        sim.boomed = []

        def submit(intent):
            hit = (intent.get("post_only") is not True) if which == "taker" else (
                intent.get("post_only") is True and intent["side"] == UP and sim._t() > 1)
            if hit and not sim.boomed:
                sim.boomed.append(round(sim._t(), 1))
                if reach:
                    send(intent)
                raise ConnectionError("timeout")
            return send(intent)
        v.submit = submit
    sim = run(tmp_path, monkeypatch, extra=extra)
    (t0,) = sim.boomed
    assert [r["state"] for r in sim.ex._ledger["orders"].values()].count(X.UNCERTAIN) == 1
    assert [e for e in sends(sim) if e[1] > t0] == []
    assert len(IP.W.takers(sim)) == (1 if which == "taker" else 0)
    assert [g for g in gates(sim) if g[0] > t0 and (g[2].get("admitted") or (g[1] and g[1]["ok"]))] == []
    assert sim.unconfirmed_cross == [] and sim.live_max[0] <= 2


@pytest.mark.parametrize("dup", ["twice", "storm"])
def test_duplicate_acknowledgements_and_re_entered_steps(tmp_path, monkeypatch, dup):
    """Every step body run twice on the same inputs / a replayed stream of ACK and FILL hints for every
    order: the same orders as a clean run, one crossing."""
    def twice(sim):
        real = sim.ex.step

        def step(**kw):
            out = real(**kw)
            real(**kw)
            return out
        sim.ex.step = step

    def storm(sim):
        def hint():
            for oid in list(sim.venue.by_oid):
                sim.session.note_order_event(oid, "ACK")
                sim.session.note_order_event(oid, "FILL")
        for i in range(400):
            sim.clock.at.append((5.5 + 0.2 * i, hint))
    one = run(tmp_path, monkeypatch)
    sim = run(tmp_path, monkeypatch, after=twice if dup == "twice" else storm)
    check(sim)
    assert [e[:1] + e[2:] for e in sim.ev if e[1] < 270] == [e[:1] + e[2:] for e in one.ev if e[1] < 270]
    assert sim.inv == one.inv


@pytest.mark.parametrize("at,lag", [((30.,), 0), ((50., 60.), 0), ((66.,), 3), ((80.,), 0)])
def test_restart(tmp_path, monkeypatch, at, lag):
    """Process death during the adds, between withdrawal and crossing, and after the crossing: the new
    executor rebuilds from the durable ledger; nothing is duplicated, the crossing happens once."""
    one = run(tmp_path, monkeypatch, cancel_lag=lag)
    sim = run(tmp_path, monkeypatch, cancel_lag=lag, restart_at=at)
    assert sim.unconfirmed_cross == [] and sim.open_dupes == [] and sim.live_max[0] <= 2 and sim.resv_short == 0
    assert len(IP.W.takers(sim)) == 1
    tk = lambda s: [(e[2], e[3], e[4]) for e in sends(s) if e[5] is False]
    assert tk(sim) == tk(one) == [(DOWN, "0.46", "0.62")]
    def upto(s):
        return [e[:1] + e[2:] for e in opening_trace(s.ev)
                if e[1] <= 80 and not (e[0] == "SEND" and e[5] is False)]
    assert upto(sim) == upto(one)
    t_tk = next(e[1] for e in sends(sim) if e[5] is False)
    assert [g for g in gates(sim) if g[0] >= t_tk and (g[2].get("admitted") or (g[1] and g[1]["ok"]))] == []
    for s_ in (UP, DOWN):                                    # executor == venue fills
        assert D(str(sim.inv[s_]["qty"])) == A.venue_book(sim)[0][s_]


def test_the_place_guard_refuses_a_crossing_while_any_order_is_open(tmp_path, monkeypatch):
    seen = []

    def after(sim):
        ex = sim.ex
        real = ex._mh_fallback_place_fault

        def guard(market, order, *a, **k):
            out = real(market, order, *a, **k)
            seen.append((out, len(ex.live_orders())))
            return out
        ex._mh_fallback_place_fault = guard
    sim = run(tmp_path, monkeypatch, after=after)
    check(sim)
    assert seen and all(n == 0 for out, n in seen if out is None)
    ex = sim.ex
    for k, v in ON.items():
        monkeypatch.setenv(k, v)
    cid = next(c for c, r in ex._ledger["orders"].items() if r["side"] == UP)
    ex._ledger["orders"][cid]["state"] = X.LIVE              # a heavy-side order still open
    order = {"side": DOWN, "price": D("0.46"), "qty": D("0.62"), "post_only": False,
             "reason": X.TAKER_OPEN_COMPLETE_REASON}
    ex._taker_open_granted = lambda now: True                # isolate the new check from the grant gates
    ex._taker_open_probe_ok = lambda: True
    assert ex._mh_fallback_place_fault(IP.F.M0, order, None) == "MH_FALLBACK_MARKET_ORDER_OPEN"
    monkeypatch.setenv(COMB, "OFF")
    assert ex._mh_fallback_place_fault(IP.F.M0, order, None) != "MH_FALLBACK_MARKET_ORDER_OPEN"


def test_at_bid_simultaneous_opening(tmp_path, monkeypatch):
    """AT BID synchronized maker opening (both legs at the bid, re-quoted together) feeding the combined
    mode. MODELED payoffs."""
    base = dict(PP.ENV, **F_WAKE, **B.ARMS["atbid"])
    sim = run(tmp_path, monkeypatch, env=dict(base, **{TAKER: "ON", COMB: "ON"}))
    rec = run(tmp_path, monkeypatch, env=dict(base, **{TAKER: "ON", PREPAIR: "OFF"}))
    tk, = check(sim)
    assert sim.ev[:2] == [["SEND", 0.0, UP, "0.49", "0.50", True], ["SEND", 0.0, DOWN, "0.49", "0.50", True]]
    assert tk[2:5] == [DOWN, "0.46", "0.62"]
    assert [(e[3], e[4]) for e in sends(rec) if e[5] is False] == [("0.46", "0.50")]
    c, r = pay(sim), pay(rec)
    print("atbid combined", c, "recovery", r)
    assert min(c.values()) > 0 and c[UP] > r[UP] and c[DOWN] > r[DOWN]


@pytest.mark.parametrize("which", ["taker", "add"])
@pytest.mark.parametrize("diag", ["ON", None])
def test_lost_ack_on_a_venue_that_echoes_no_client_id(tmp_path, monkeypatch, which, diag):
    """As the real venue: open-order rows and order reads carry the exchange id only. The order EXISTS at the
    venue (the crossing fills) but its answer is lost. The lost-ACK diagnostic (owner review of 8a3994e32)
    may describe a lookalike; it never adopts one. Ledger row stays UNCERTAIN with no venue id, nothing is
    booked from it, nothing further is sent, and the unidentified order is never cancelled by us."""
    import datetime as dt

    def extra(sim):
        v = sim.venue
        send, read, opn = v.submit, v.order, v.open_orders
        sim.boomed, sim.t_ins = [], {}

        def submit(intent):
            hit = (intent.get("post_only") is not True) if which == "taker" else (
                intent.get("post_only") is True and intent["side"] == UP and sim._t() > 1)
            ack = send(intent)
            sim.t_ins[ack["order_id"]] = dt.datetime.fromtimestamp(sim.clock(), dt.timezone.utc)
            if hit and not sim.boomed:
                sim.boomed.append((round(sim._t(), 1), ack["order_id"]))
                raise ConnectionError("timeout")
            return ack

        def order(oid):
            i = v.by_oid[oid]
            wire = D(str(i["price"])) if i["side"] == UP else D(1) - D(str(i["price"]))
            return dict(read(oid), marketSlug=i["market"], price={"value": str(wire)},
                        intent="ORDER_INTENT_BUY_LONG" if i["side"] == UP else "ORDER_INTENT_BUY_SHORT",
                        participateDontInitiate=i.get("post_only") is True,
                        insertTime=sim.t_ins[oid].isoformat())

        def acts(slug):
            return [{"type": "ACTIVITY_TYPE_TRADE", "trade": {
                "marketSlug": slug, "isAggressor": i.get("post_only") is not True,
                ("aggressorExecution" if i.get("post_only") is not True else "passiveExecution"):
                    {"order": {"id": oid}}}}
                    for oid, i in v.by_oid.items() if D(str(v.cum[oid])) > 0]
        v.submit, v.order = submit, order
        v.open_orders = lambda: [{k: x for k, x in r.items() if k != "clientOrderId"} for r in opn()]
        v.recent_activities = acts
    env = dict(ON, **({X.UNCERTAIN_RECOVER_ENV: diag} if diag else {}))
    sim = run(tmp_path, monkeypatch, env=env, extra=extra)
    (t0, lost_oid), = sim.boomed
    rows = sim.ex._ledger["orders"].values()
    (unc,) = [r for r in rows if r["state"] == X.UNCERTAIN]
    assert unc["venue_order_id"] is None and D(unc["filled_qty"]) == 0
    assert not sim.ex.owns_venue_order_id(lost_oid)
    assert lost_oid not in [oid for oid, _ in sim.venue.cancelled]            # never cancelled by us
    assert [e for e in sends(sim) if e[1] > t0] == []                         # nothing resent or added
    assert len(IP.W.takers(sim)) == (1 if which == "taker" else 0)
    assert sim.unconfirmed_cross == [] and sim.live_max[0] <= 2
    assert [g for g in gates(sim) if g[0] > t0 and (g[2].get("admitted") or (g[1] and g[1]["ok"]))] == []
    if diag:
        note = unc["recover_note"]
        assert note["adopted"] is False and note["why"] in (
            "UNIQUE_ATTRIBUTE_MATCH_NOT_PROOF", "NO_MATCH", "INCOMPLETE", "AMBIGUOUS"), note
        print(which, note)
    else:
        assert "recover_note" not in unc
    if which == "taker":                 # the venue holds a fill this ledger does not: the documented gap
        assert A.venue_book(sim)[0][DOWN] > D(str(sim.inv[DOWN]["qty"])) == 0
