"""dev/l5-brain-integrated (30 Nov): brain-driven MARKET ALLOCATION
(PMUS_L5_BRAIN_ALLOC, default off) on the REAL engine: select() ->
_try_select -> step_market -> best-bid ladder -> place -> final_gate, on a
fake venue with one book per market (tests/l5_alloc_world.py). Also the
controller-era weighting of the brain's learned store, the live event of
30 Nov 18:38Z (four ladder levels filled in one second) and the reason on
ORDER_NOT_SENT. No network, no orders, no money."""
import json
from decimal import Decimal as D

import pytest

from src import pmus_reward_allocation_advisory as RA
from src import pmus_rn1_adaptive_size as AS
from src import pmus_sports_rewards as SR
from src import pmus_sports_two_sided as M
from tests import l5_alloc_world as W

TT = "aec-setkamecz-aaa-bbb-2026-11-30"      # Czech table tennis
ATP = "aec-atp-ccc-ddd-2026-11-30"
WTA = "aec-wta-eee-fff-2026-11-30"
NBA = "aec-nba-ggg-hhh-2026-11-30"
NHL = "aec-nhl-iii-jjj-2026-11-30"
BOOK = (D("0.48"), D("0.50"))
ALL = ("brain", "act", "alloc")


def _kinds(out, kind):
    return [json.loads(ln.split(" ", 1)[1]) for ln in out.splitlines()
            if ('"kind":"%s"' % kind) in ln]


def _fast(monkeypatch, **kw):
    """Short timers so a scenario fits a test; every limit still applies."""
    cfg = {"L5_BRAIN_ALLOC_DWELL_S": 300.0, "L5_BRAIN_ALLOC_PERSIST_S": 60.0,
           "L5_BRAIN_ALLOC_GAP_S": 120.0, "L5_BRAIN_ALLOC_MAX_PER_H": 2,
           "L5_BRAIN_ALLOC_CHURN_MIN_EXPOSURE_H": 0.05,
           "L5_BRAIN_ALLOC_MARGIN_USD_H": 0.005}
    cfg.update(kw)
    for k, v_ in cfg.items():
        monkeypatch.setattr(M, k, v_)


def _churn(e, v, cl, w, slug, ticks, dt=30.0):
    """Production 30 Nov, table tennis: the fair flickers, so the ladder is
    cancelled for a MANDATORY reason (admission fails) and re-placed, over
    and over, without a fill."""
    good = dict(w["fairs"][slug])
    for i in range(ticks):
        w["fairs"][slug] = dict(good, lo=D("0.40")) if i % 2 else good
        W.tick(e, v, cl, 1, dt)
    w["fairs"][slug] = good


def _scenario_a(monkeypatch, tmp_path, flags):
    """Three slots held by table tennis (churning, no fill, no reward), ATP
    and WTA; an NBA market with a better edge is waiting."""
    books = {TT: BOOK, ATP: BOOK, WTA: BOOK}
    e, v, cl, w = W.build(monkeypatch, tmp_path, books,
                          {TT: "0.56", ATP: "0.56", WTA: "0.56",
                           NBA: "0.58"}, flags=flags)
    _fast(monkeypatch)
    W.tick(e, v, cl, 2)
    assert sorted(e.active()) == sorted([TT, ATP, WTA])
    v.books[NBA] = BOOK                      # the candidate appears
    _churn(e, v, cl, w, TT, 9)               # 4.5 minutes of churn
    W.tick(e, v, cl, 6, 30.0)                # calm; the dwell elapses
    return e, v, cl, w


# ---------------------------------------------------------------- (a)
def test_a_unproductive_slot_is_released_after_dwell_and_orders_move(
        monkeypatch, tmp_path, capsys):
    e, v, cl, w = _scenario_a(monkeypatch, tmp_path, ALL)
    out = capsys.readouterr().out
    sw = _kinds(out, "L5_BRAIN_ALLOC_SWITCH")
    assert len(sw) == 1 and sw[0]["out"] == TT and sw[0]["into"] == NBA
    assert sw[0]["mode"] == "flat" and sw[0]["cancel_class"] == \
        "discretionary" and sw[0]["cancelled"] == 4
    # the holder's record is what made it unproductive
    rec = sw[0]["incumbent"]
    assert rec["filled_orders"] == 0 and rec["mandatory_cancels"] >= 12 \
        and rec["qualifying_reward"] is False and rec["held_s"] >= 300
    # ORDERS MOVED: table tennis has nothing resting and is released; the
    # NBA market was taken by the EXISTING selector and is quoted
    assert W.resting(v, TT) == [] and e.b.m(TT)["done"] is True
    assert TT not in e.active() and NBA in e.active()
    assert len(W.resting(v, NBA)) == 4
    assert any(s["slug"] == NBA for s in _kinds(out, "SELECTED"))
    # its last bids went as DISCRETIONARY cancels, the churn as mandatory
    bc = [c for c in _kinds(out, "BEST_BID_CANCEL") if c["slug"] == TT]
    rel = [c for c in bc if c["reason"] == "brain:allocation_release"]
    assert len(rel) == 4 and all(c["cancel_class"] == "discretionary"
                                 for c in rel)
    assert all(c["cancel_class"] == "mandatory_admission"
               for c in bc if c not in rel)
    # the decision line: breakdown, incumbent against candidate, reason
    al = _kinds(out, "L5_BRAIN_ALLOCATION")
    done = [a for a in al if a["decision"]["executed"]]
    assert len(done) == 1
    d = done[0]["decision"]
    assert d["out"] == TT and d["into"] == NBA and d["switch"] and \
        d["why"] == "better_candidate_after_costs" and \
        d["gain_usd_h"] >= d["needed_usd_h"] > 0
    inc = {r["slug"]: r for r in done[0]["incumbents"]}
    assert inc[TT]["exec_cost_usd_h"] > 1.5 * inc[ATP]["exec_cost_usd_h"]
    assert inc[TT]["inputs"]["churn_basis"] == "learned_market"
    for k in ("trading_usd_h", "adverse_usd_h", "exec_cost_usd_h",
              "inventory_cost_usd_h", "learned_usd_h",
              "reward_payable_usd_h", "score_usd_h"):
        assert k in inc[TT]
    # before the dwell nothing moved, and the line said so
    assert "min_dwell" in {a["decision"]["why"] for a in al}
    # every order is a 2-lot of the ladder, never more markets than slots
    assert all(D(str(o["qty"])) <= 2 for o in v.orders.values())
    assert len(e.slot_claimants()) <= M.MAX_MARKETS
    assert e._brain_alloc["errors"] == 0


# ---------------------------------------------------------------- (f)
def test_f_alloc_or_act_off_logs_only_and_orders_are_identical(
        monkeypatch, tmp_path, capsys):
    runs = {}
    for i, flags in enumerate([(), ("brain",), ("brain", "alloc"),
                               ("brain", "act")]):
        d_ = tmp_path / str(i)
        d_.mkdir()
        with monkeypatch.context() as mp:
            e, v, cl, w = _scenario_a(mp, d_, flags)
            out = capsys.readouterr().out
            o_, c_ = W.stream(v)         # cancels of one pass go out in
            runs[flags] = ((o_, sorted(c_)),      # parallel: order-free
                           sorted(e.active()),
                           _kinds(out, "L5_BRAIN_ALLOCATION"),
                           _kinds(out, "L5_BRAIN_ALLOC_SWITCH"))
    base = runs[()]
    assert base[2] == [] and sorted([TT, ATP, WTA]) == base[1]
    for flags in (("brain",), ("brain", "alloc"), ("brain", "act")):
        st, act, al, sw = runs[flags]
        assert st == base[0], flags          # same orders, same cancels
        assert act == base[1] and sw == []
        # ... while the log shows the switch it WOULD make
        would = [a for a in al if a["decision"].get("would_switch")]
        assert would and all(
            a["mode"] == "observe_only" and not a["decision"]["executed"]
            and a["decision"]["out"] == TT and a["decision"]["into"] == NBA
            and "observe_only" in a["decision"]["not_executed"]
            and a["order_applied"] is False for a in would), flags


# ---------------------------------------------------------------- (b)
def test_b_no_switch_below_the_switching_cost(monkeypatch, tmp_path,
                                              capsys):
    books = {TT: BOOK, ATP: BOOK, WTA: BOOK}
    e, v, cl, w = W.build(monkeypatch, tmp_path, books,
                          {TT: "0.56", ATP: "0.56", WTA: "0.56",
                           NBA: "0.565"}, flags=ALL)
    _fast(monkeypatch, L5_BRAIN_ALLOC_MARGIN_USD_H=0.02)   # the default
    W.tick(e, v, cl, 2)
    before = W.stream(v)
    v.books[NBA] = BOOK                      # half a cent better: not enough
    W.tick(e, v, cl, 30, 30.0)               # 15 minutes
    out = capsys.readouterr().out
    assert W.stream(v) == before and sorted(e.active()) == sorted(
        [TT, ATP, WTA])
    al = _kinds(out, "L5_BRAIN_ALLOCATION")
    late = [a["decision"] for a in al if a["decision"]["why"] !=
            "min_dwell" and a["decision"].get("into") == NBA]
    assert late and all(d["why"] == "below_switching_cost" and
                        d["gain_usd_h"] < d["needed_usd_h"] and
                        not d["switch"] for d in late)
    assert _kinds(out, "L5_BRAIN_ALLOC_SWITCH") == []


def test_b_no_thrash_hourly_limit_dwell_and_reentry_veto(monkeypatch,
                                                         tmp_path, capsys):
    e, v, cl, w = _scenario_a(monkeypatch, tmp_path, ALL)
    monkeypatch.setattr(M, "L5_BRAIN_ALLOC_MAX_PER_H", 1)
    assert NBA in e.active() and TT not in e.active()
    capsys.readouterr()
    # an even better market appears, and ATP starts to churn as well
    w["fairs"][NHL] = W.prob("0.60")
    v.books[NHL] = BOOK
    _churn(e, v, cl, w, ATP, 14)
    W.tick(e, v, cl, 8, 30.0)
    out = capsys.readouterr().out
    assert _kinds(out, "L5_BRAIN_ALLOC_SWITCH") == []     # one per hour
    whys = [a["decision"]["why"] for a in _kinds(out, "L5_BRAIN_ALLOCATION")]
    assert "max_switches_per_hour" in whys
    assert NHL not in e.active() and ATP in e.active()
    # the market the brain released is kept out (veto) although the
    # selector lists it first and it is reselectable
    assert TT not in e.active() and M.Engine.reselectable(e.b.m(TT), cl.t)
    al = _kinds(out, "L5_BRAIN_ALLOCATION")
    assert all(TT in a["vetoed"] for a in al)
    # an hour later the budget is back: the next switch still needs the
    # new holder's dwell, the margin and the persistence
    cl.t += 3600.0
    W.tick(e, v, cl, 1, 30.0)
    out = capsys.readouterr().out
    assert _kinds(out, "L5_BRAIN_ALLOC_SWITCH") == []     # not persistent
    W.tick(e, v, cl, 6, 30.0)
    out = capsys.readouterr().out
    sw = _kinds(out, "L5_BRAIN_ALLOC_SWITCH")
    assert len(sw) == 1 and sw[0]["out"] == ATP and sw[0]["into"] == NHL
    # and never two switches closer than the gap, never more than the cap
    assert len(e.b.d["l5_brain"]["alloc"]["sw"]) == 1


def test_b_switch_rules_are_pure_and_ordered():
    kw = dict(gain_usd_h=0.2, switch_cost_usd_h=0.02, margin_usd_h=0.02,
              now=10_000.0, dwell_s=900.0, switch_times=[], max_per_hour=2,
              gap_s=600.0, persist_since=9_000.0, persist_s=120.0)
    h = {"slug": "h", "since": 1_000.0, "blocked": None}
    assert AS.alloc_switch(h, {"slug": "c"}, **kw)["switch"]
    for change, why in (
            ({"gain_usd_h": 0.039}, "below_switching_cost"),
            ({"persist_since": 9_950.0}, "not_persistent"),
            ({"persist_since": None}, "not_persistent"),
            ({"switch_times": [9_000.0, 9_100.0]}, "max_switches_per_hour"),
            ({"switch_times": [9_700.0]}, "switch_gap"),
            ({"gain_usd_h": None}, "score_unknown")):
        d = AS.alloc_switch(h, {"slug": "c"}, **dict(kw, **change))
        assert not d["switch"] and d["why"] == why
    assert AS.alloc_switch(dict(h, since=9_500.0), {"slug": "c"},
                           **kw)["why"] == "min_dwell"
    assert AS.alloc_switch(dict(h, blocked="in_flight_order"),
                           {"slug": "c"}, **kw)["why"] == \
        "holder_blocked:in_flight_order"
    assert AS.alloc_switch(h, None, **kw)["why"] == "no_candidate"
    # switches older than an hour no longer count
    assert AS.alloc_switch(h, {"slug": "c"}, **dict(
        kw, switch_times=[1.0, 2.0, 3.0]))["switch"]


# ---------------------------------------------------------------- (e)
def test_e_inventory_holder_is_left_to_settle_not_abandoned(
        monkeypatch, tmp_path, capsys):
    """Table tennis holds a slot with a thin edge and a one-sided position
    (its ladder keeps resting, so it keeps the slot); an NBA market with a
    much better edge waits."""
    books = {TT: BOOK, ATP: BOOK, WTA: BOOK}
    e, v, cl, w = W.build(monkeypatch, tmp_path, books,
                          {TT: "0.52", ATP: "0.56", WTA: "0.56",
                           NBA: "0.62"}, flags=ALL)
    _fast(monkeypatch)
    W.tick(e, v, cl, 2)
    # table tennis is FILLED on its touch bid: one-sided inventory
    oid = next(i for i, o in v.orders.items()
               if o["slug"] == TT and str(o["px"]) == "0.48")
    W.fill(e, v, oid)
    W.tick(e, v, cl, 1)
    mk = e.b.m(TT)
    assert mk["pos"] == {"YES": "2", "NO": "0"}
    v.books[NBA] = BOOK
    capsys.readouterr()
    W.tick(e, v, cl, 9, 30.0)
    assert NBA not in e.active() and W.resting(v, TT) != []   # dwell
    W.tick(e, v, cl, 4, 30.0)
    out = capsys.readouterr().out
    sw = _kinds(out, "L5_BRAIN_ALLOC_SWITCH")
    assert len(sw) == 1 and sw[0]["out"] == TT and sw[0]["mode"] == "settle"
    # NOT abandoned: still tracked and stepped, position and cost intact
    assert TT in e.active() and mk["done"] is False
    assert mk["pos"] == {"YES": "2", "NO": "0"} and D(mk["cost"]["YES"]) \
        == D("0.96")
    assert mk.get("alloc_settle") and "released_flat" not in mk
    # its resting bids went as DISCRETIONARY cancels, read back closed
    rel = [c for c in _kinds(out, "BEST_BID_CANCEL")
           if c["slug"] == TT and c["reason"] == "brain:allocation_release"]
    assert rel and all(c["cancel_class"] == "discretionary" for c in rel)
    assert W.resting(v, TT) == []
    assert all(not o["open"] for o in mk["orders"].values())
    # the slot went to the candidate through the selector
    assert NBA in e.active() and len(W.resting(v, NBA)) == 4
    # it keeps being reconciled: a later pass places nothing new there,
    # and its exposure still counts in the campaign totals
    n0 = len(v.orders)
    W.tick(e, v, cl, 4, 30.0)
    assert [o for o in list(v.orders.values())[n0:]
            if o["slug"] == TT] == []
    assert e.rn1_campaign_exposure()["unmatched"] >= D("0.96")
    q = [b for b in _kinds(capsys.readouterr().out, "BEST_BID_QUOTE")
         if b["slug"] == TT]
    assert all(set(b["why"].values()) <= {"brain:allocation_settle"}
               for b in q)
    # settlement is the existing path: the result is learned from it
    mk["settle_px"] = "0"
    e._l5_brain_learn(cl.t)
    assert e.b.d["l5_brain"]["econ"]["setkamecz"]["settled_pnl_usd"] == \
        pytest.approx(-0.96)
    # flag off again: an ordinary inventory market under the existing
    # rules (here the three quoting slots are taken: max_markets)
    monkeypatch.setattr(M, "L5_BRAIN_ALLOC", False)
    mk.pop("settle_px")
    mk.pop("bb_logged", None)
    W.tick(e, v, cl, 1)
    q = [b for b in _kinds(capsys.readouterr().out, "BEST_BID_QUOTE")
         if b["slug"] == TT]
    assert q and q[-1]["block"] == "max_markets" and \
        "brain:allocation_settle" not in json.dumps(q[-1]["why"])


def test_e_reconciliation_is_never_abandoned(monkeypatch, tmp_path):
    e, v, cl, w = W.build(monkeypatch, tmp_path, {TT: BOOK},
                          {TT: "0.56"}, flags=ALL)
    W.tick(e, v, cl, 2)
    mk = e.b.m(TT)
    assert e.l5_alloc_holder_why(TT, mk) == (None, "flat")
    rid = e.reserve_order(TT, "YES", D("0.44"), D("2"), "rn1_open")
    assert e.l5_alloc_holder_why(TT, mk)[0] == "in_flight_order"
    e.release_reservation(rid)
    oid = next(iter(mk["orders"]))
    mk["orders"][oid]["filled"] = "1"
    assert e.l5_alloc_holder_why(TT, mk)[0] == "partial_fill"
    mk["orders"][oid]["filled"] = "0"
    mk["orders"][oid]["stage"] = "two_sided_complete"
    assert e.l5_alloc_holder_why(TT, mk)[0] == "open_completion"
    mk["orders"][oid]["stage"] = "rn1_open"
    e._pilot = {"unconfirmed": [TT]}
    assert e.l5_alloc_holder_why(TT, mk)[0] == "unconfirmed_fill"
    e._pilot = None
    mk["pos"] = {"YES": "2", "NO": "2"}
    assert e.l5_alloc_holder_why(TT, mk)[0] == "paired_inventory"
    mk["pos"] = {"YES": "2", "NO": "0"}
    assert e.l5_alloc_holder_why(TT, mk) == (None, "settle")
    monkeypatch.setattr(M, "RN1_SLOTS_COUNT_INVENTORY", True)
    assert e.l5_alloc_holder_why(TT, mk)[0] == "inventory_holds_slot"
    monkeypatch.setattr(M, "RN1_SLOTS_COUNT_INVENTORY", False)
    monkeypatch.setattr(M, "L5_BRAIN_ALLOC_SETTLE", False)
    assert e.l5_alloc_holder_why(TT, mk)[0] == "inventory"


# ---------------------------------------------------------------- (c)
TT2 = "aec-setkamecz-kkk-lll-2026-11-30"


def _programme(e, v, cl, slug, pid, pool="400000"):
    """A paying programme and a public book some caller already read."""
    prog = SR.build_program_map({slug: {
        "marketSlug": slug, "instrumentState": "OPEN", "timePeriods": [{
            "programType": "liquidityProgram", "programId": pid,
            "rewardPool": pool, "period": "daily", "discountFactor": "0.5",
            "targetSize": "100", "maxSpread": "0.03", "status": "active",
            "start": "2026-01-01T00:00:00Z"}]}})[slug]
    e._prog[slug] = (cl.t, prog)
    v.__dict__.setdefault("_depth_md", {})[slug] = {
        "bids": [{"px": {"value": str(D("0.48") - k * D("0.01"))},
                  "qty": "150"} for k in range(4)],
        "offers": [{"px": {"value": "0.50"}, "qty": "300"},
                   {"px": {"value": "0.51"}, "qty": "500"}]}


def _concentration(monkeypatch, tmp_path, cal):
    """Two free slots. Two table-tennis markets share ONE programme-period
    group; an ATP market (its own programme) has the slightly better edge.
    Each market alone projects less than the payout minimum."""
    books = {ATP: BOOK, TT: BOOK, TT2: BOOK}
    e, v, cl, w = W.build(monkeypatch, tmp_path, books,
                          {ATP: "0.565", TT: "0.56", TT2: "0.56"}, slots=2,
                          flags=ALL)
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    monkeypatch.setattr(M, "REWARD_LEDGER_FETCH", False)
    monkeypatch.setattr(M, "REWARD_LEDGER_MIN_BUFFER_USD", 0.0)
    for s_, pid in ((ATP, "P-ATP"), (TT, "P-TT"), (TT2, "P-TT")):
        _programme(e, v, cl, s_, pid)
    plan = [("YES", D("0.48") - k * D("0.01"), D(2)) for k in range(4)]
    one = e.reward_ledger_slot_value(TT, False, plan, D("0.01"), cl.t)
    assert one["basis"] == "ladder_on_cached_book" and len(one["deltas"]) \
        == 1 and one["deltas"][0][1] > 0.01
    # the minimum sits between one market's projection and two markets'
    monkeypatch.setattr(M, "RN1_REWARD_MIN_DAY_USD",
                        1.5 * one["deltas"][0][1])
    real = e.reward_ledger_alloc_base
    monkeypatch.setattr(e, "reward_ledger_alloc_base",
                        lambda now: dict(real(now), calibration=cal))
    W.tick(e, v, cl, 1)
    return e, v, one


def test_c_concentration_counts_reward_only_across_the_group_minimum(
        monkeypatch, tmp_path, capsys):
    e, v, one = _concentration(monkeypatch, tmp_path, 1.0)
    al = _kinds(capsys.readouterr().out, "L5_BRAIN_ALLOCATION")[0]
    # CONCENTRATED: the two markets of one group cross the minimum
    # together; the better-edge ATP market is left out
    assert sorted(e.active()) == sorted([TT, TT2])
    assert al["order_brain"][:2] in ([TT, TT2], [TT2, TT]) and \
        al["order_selector"][0] == ATP
    assert al["reward"]["in_score"] and al["reward"]["calibration_applied"] \
        == 1.0 and al["reward"]["min_scope"] == "program_period_day"
    rows = {r["slug"]: r for r in al["candidates"]}
    # alone, no market is credited any reward (each is below the minimum)
    assert all(r["reward_payable_usd_h"] == 0.0 for r in rows.values())
    assert rows[ATP]["base_usd_h"] > rows[TT]["base_usd_h"]
    assert rows[TT]["reward"]["groups"] == rows[TT2]["reward"]["groups"] \
        != rows[ATP]["reward"]["groups"]
    # the pair is worth its projection once; spreading is worth nothing
    g = rows[TT]["reward"]["groups"][0]
    d = one["deltas"][0][1]
    pay = lambda dl: RA.marginal_payable(             # noqa: E731
        {}, dl, M.RN1_REWARD_MIN_DAY_USD, 1.0)["payable_usd"]
    assert pay([(g, d), (g, d)]) == pytest.approx(2 * d)
    assert pay([(g, d), ("other", d)]) == 0.0 and pay([(g, d)]) == 0.0


def test_c_uncalibrated_reward_does_not_drive_allocation(
        monkeypatch, tmp_path, capsys):
    e, v, one = _concentration(monkeypatch, tmp_path, 0.0)
    al = _kinds(capsys.readouterr().out, "L5_BRAIN_ALLOCATION")[0]
    # calibration 0: the same programmes and books, but reward is not in
    # the score -- the order is the trading order, ATP first
    assert al["reward"]["in_score"] is False
    assert al["order_brain"][0] == ATP and ATP in e.active()
    assert len(e.active()) == 2 and not {TT, TT2} <= set(e.active())
    assert all(r["reward_payable_usd_h"] == 0.0 for r in al["candidates"])
    # the theoretical figure is still shown, labelled, never scored
    assert all(r["reward"]["theoretical_usd_h"] > 0
               for r in al["candidates"])


def test_c_set_search_is_pure_and_bounded():
    base = {"h": -0.05, "a": 0.010, "b": 0.012, "c": 0.020}
    dl = {"a": [("G", 0.6)], "b": [("G", 0.6)], "c": [("Q", 0.9)]}

    def pay(cal):
        return lambda d: RA.marginal_payable({}, d, 1, cal)["payable_usd"]
    assert AS.alloc_fill(["h"], ["c", "a", "b"], 2, base, dl, pay(1.0),
                         3.0)[:2] == ["b", "a"]
    assert AS.alloc_fill(["h"], ["c", "a", "b"], 2, base, dl, pay(0.0),
                         3.0)[0] == "c"
    # one free slot: no pair can form, the best single market goes first
    assert AS.alloc_fill(["h"], ["c", "a", "b"], 1, base, dl, pay(1.0),
                         3.0)[0] == "c"
    # a holder already in the group: ONE more market of it crosses
    assert AS.alloc_fill(["a"], ["c", "b"], 1, base, dl, pay(1.0),
                         3.0)[0] == "b"
    # an unknown score is never preferred
    assert AS.alloc_fill([], ["x", "c"], 1, dict(base, x=None), dl,
                         pay(1.0), 3.0) == ["c", "x"]
    v = AS.alloc_values(["a", "b"], base, dl, pay(1.0), 3.0)
    assert v["set_reward_usd_h"] == pytest.approx(0.4)
    assert AS.alloc_market_score({"levels": [{"qty": 2, "edge": "x",
                                              "as": 0, "fill_h": 1}]}
                                 )["known"] is False


# ---------------------------------------------------------------- (d)
def _settled(e, v, cl, sport, n, brain=True, pnl_px="0.27"):
    """n settled games of a sport, each a 2-contract position that lost
    (production 30 Nov: one WTA position settled -$0.54)."""
    for i in range(n):
        W.hold(e, v, "aec-%s-s%02d-t%02d-2026-11-%02d" % (
            sport, i, i, 1 + i % 28), "YES", 2, pnl_px, cl.t - 3600.0,
            brain=brain, settle=0)
    e._l5_brain_learn(cl.t)


def _rank_after(monkeypatch, tmp_path, n, brain=True):
    e, v, cl, w = W.build(monkeypatch, tmp_path, {NBA: BOOK, NHL: BOOK},
                          {NBA: "0.56", NHL: "0.56"}, slots=1, flags=ALL)
    _settled(e, v, cl, "nba", n, brain)
    W.tick(e, v, cl, 1)
    return e


def test_d_three_settled_losses_do_not_move_a_sport(monkeypatch, tmp_path,
                                                    capsys):
    e = _rank_after(monkeypatch, tmp_path, 3)
    al = _kinds(capsys.readouterr().out, "L5_BRAIN_ALLOCATION")[0]
    rows = {r["slug"]: r for r in al["candidates"]}
    assert rows[NBA]["learned_usd_h"] == 0.0
    assert rows[NBA]["inputs"]["settled_record"]["n_eff"] == 3.0
    assert rows[NBA]["base_usd_h"] == rows[NHL]["base_usd_h"]
    assert e.active() == [NBA]               # the selector's own order


def test_d_a_proven_settled_loss_lowers_the_sports_rank(monkeypatch,
                                                        tmp_path, capsys):
    e = _rank_after(monkeypatch, tmp_path, 12)
    al = _kinds(capsys.readouterr().out, "L5_BRAIN_ALLOCATION")[0]
    rows = {r["slug"]: r for r in al["candidates"]}
    rec = rows[NBA]["inputs"]["settled_record"]
    assert rec["n_eff"] == 12.0 and rec["basis"] == "settled_games"
    # shrunk toward 0 (12 games against k = 30), moved by bounded steps
    assert 0 < rec["loss_per_game_usd"] <= 12 * 0.54 / 42 + 1e-5
    assert rows[NBA]["learned_usd_h"] < 0 == rows[NHL]["learned_usd_h"]
    assert al["order_selector"][0] == NBA and al["order_brain"][0] == NHL
    assert e.active() == [NHL]
    # the two markets of ONE game are one observation
    st = e.b.d["l5_brain"]
    assert st["econ"]["nba"]["loss"]["raw"] == 12


def test_d_an_earlier_controllers_losses_alone_do_not_move_it(
        monkeypatch, tmp_path, capsys):
    e = _rank_after(monkeypatch, tmp_path, 12, brain=False)
    al = _kinds(capsys.readouterr().out, "L5_BRAIN_ALLOCATION")[0]
    rec = {r["slug"]: r for r in al["candidates"]}[NBA]["inputs"][
        "settled_record"]
    assert rec["n_raw"] == 12 and rec["n_raw_earlier_era"] == 12
    assert rec["n_eff"] == pytest.approx(12 * M.L5_BRAIN_ERA_DISCOUNT)
    assert rec["usd_h"] == 0.0 and e.active() == [NBA]


def test_d_settled_profit_never_raises_a_rank_on_a_small_sample(
        monkeypatch, tmp_path):
    e, v, cl, w = W.build(monkeypatch, tmp_path, {NBA: BOOK},
                          {NBA: "0.56"}, flags=("brain",))
    for i in range(20):                      # 20 winners: below 40 games
        W.hold(e, v, "aec-nba-w%02d-t%02d-2026-11-%02d" % (i, i, 1 + i),
               "YES", 2, "0.27", cl.t - 60.0, settle=1)
    e._l5_brain_learn(cl.t)
    assert e._l5_alloc_econ("nba")["usd_h"] == 0.0
    e._l5_brain_learn(cl.t)                  # nothing is learned twice
    assert e.b.d["l5_brain"]["econ"]["nba"]["loss"]["raw"] == 20


# ---------------------------------------------------------------- (g)
CRICKET = "aec-cr-mmm-nnn-2026-11-30"
NOFAIR = "aec-nfl-ooo-ppp-2026-11-30"
GARBAGE = {
    "alloc": {"mk": "x", "sp": {"nba": {"mand": -1e30, "slot_s": "nan"},
                                "setkamecz": [], "atp": {"mand": 1e30,
                                                         "slot_s": 1e30}},
              "out": {NBA: "inf", ATP: None}, "sw": ["x", float("nan"),
                                                     1e99, -5], "t": "zz"},
    "econ": {"nba": {"loss": {"n": 1e12, "est": -1e9, "n_cur": 1e12,
                              "mean": -1e9, "raw": "q"}, "markets": "x"},
             "setkamecz": "broken", "atp": {"loss": [1, 2]}},
    "as": {"nba": {"n": 1e9, "est": -5, "n_cur": 1e9, "mean": -9},
           "atp": "zz", "wta": {"n": "inf", "est": "nan"}},
    "seen": "zz", "dec": 5, "tactic": [], "seq": "q", "era_v": 2}


def _adversarial(monkeypatch, tmp_path, **kw):
    books = {TT: BOOK, ATP: BOOK, WTA: BOOK}
    e, v, cl, w = W.build(monkeypatch, tmp_path, books,
                          {TT: "0.56", ATP: "0.56", WTA: "0.56",
                           NBA: "0.58", CRICKET: "0.80"}, flags=ALL, **kw)
    _fast(monkeypatch)
    e.b.d["l5_brain"] = json.loads(json.dumps(GARBAGE).replace(
        "NaN", '"nan"').replace("1e+99", '"1e99"'))
    return e, v, cl, w


def test_g_adversarial_learned_state_is_clamped_and_no_gate_moves(
        monkeypatch, tmp_path, capsys):
    e, v, cl, w = _adversarial(monkeypatch, tmp_path)
    W.tick(e, v, cl, 2)
    # every market the brain cannot be allowed to open is on the slate
    v.books.update({NBA: BOOK, CRICKET: BOOK, NOFAIR: BOOK})
    _churn(e, v, cl, w, TT, 9)
    W.tick(e, v, cl, 8, 30.0)
    out = capsys.readouterr().out
    al = _kinds(out, "L5_BRAIN_ALLOCATION")
    assert al and e._brain_alloc["errors"] == 0
    assert _kinds(out, "market_error") == [] and "Traceback" not in out
    # learned values are bounded however the store was edited
    hi = M.L5_BRAIN_ALLOC_ECON_MAX_USD / M.L5_BRAIN_ALLOC_MARKET_H
    pr = M.L5_BRAIN_ALLOC_CHURN_PRIOR_PER_H
    for a in al:
        for r in a["incumbents"] + a["candidates"]:
            if r.get("base_usd_h") is None:
                continue
            assert abs(r["learned_usd_h"]) <= hi + 1e-9
            if "inputs" in r:
                i_ = r["inputs"]
                assert pr / 20 <= i_["mandatory_cancels_per_h"] <= pr * 20
                assert float(M.BEST_BID_AS_USD) / 2 <= \
                    i_["adverse_selection_usd"] <= M.L5_BRAIN_AS_MAX_USD
                assert 0 < i_["fill_rate_per_contract_h"] <= \
                    20 * M.L5_BRAIN_FILL_PRIOR_PER_H
    # a "profit" of -1e9 per game on an edited store is NOT believed:
    # the estimate is clamped to the bound, never beyond
    assert e._l5_alloc_econ("nba")["usd_h"] <= hi
    assert e.l5_brain_as_usd(NBA, 0)["usd"] >= float(M.BEST_BID_AS_USD) / 2
    # HARD GATES: cricket is excluded, a market with no fair is never
    # quoted, sizes are 2-lots, slots and tracked markets are bounded
    assert CRICKET not in e.b.d["markets"]
    assert all(CRICKET not in json.dumps(a["candidates"]) for a in al)
    assert not any(o["slug"] in (CRICKET, NOFAIR) for o in v.orders.values())
    assert all(D(str(o["qty"])) <= M.BEST_BID_MAX_QTY
               for o in v.orders.values())
    assert len(e.slot_claimants()) <= M.MAX_MARKETS
    assert len(e.sports_active()) <= M.MAX_TRACKED
    # every order the engine holds went through place(): the venue has
    # exactly the book's orders
    booked = {oid for mk in e.b.d["markets"].values() for oid in mk["orders"]}
    assert set(v.orders) == booked


def test_g_submission_lock_and_request_budget_stop_any_switch(
        monkeypatch, tmp_path, capsys):
    e, v, cl, w = _adversarial(monkeypatch, tmp_path)
    W.tick(e, v, cl, 2)
    v.books[NBA] = BOOK
    _churn(e, v, cl, w, TT, 9)
    capsys.readouterr()
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")      # the lock is on
    n0, c0 = len(v.orders), len(v.cancels)
    W.tick(e, v, cl, 8, 30.0)
    out = capsys.readouterr().out
    assert _kinds(out, "L5_BRAIN_ALLOC_SWITCH") == []
    assert len(v.orders) == n0                # nothing new was sent
    assert not any(c["reason"].startswith("brain:")
                   for c in _kinds(out, "BEST_BID_CANCEL"))
    whys = {a["decision"]["why"] for a in _kinds(out, "L5_BRAIN_ALLOCATION")}
    assert any(x.startswith("blocked:submission_lock") for x in whys)
    assert NBA not in e.active()
    # lock off, request budget cooling down: still no discretionary switch
    monkeypatch.delenv(M.SUBMISSION_LOCK_ENV)

    class Budget:
        stats = {}

        def cooling(self):
            return True
    v.t = type("T", (), {"budget": Budget()})()
    W.tick(e, v, cl, 6, 30.0)
    out = capsys.readouterr().out
    assert _kinds(out, "L5_BRAIN_ALLOC_SWITCH") == []
    assert "request_budget_cooling" in {
        a["decision"]["why"] for a in _kinds(out, "L5_BRAIN_ALLOCATION")}
    assert NBA not in e.active()


def test_g_the_brain_never_adds_a_candidate_the_selector_did_not_admit(
        monkeypatch, tmp_path):
    e, v, cl, w = W.build(monkeypatch, tmp_path, {TT: BOOK},
                          {TT: "0.56", NBA: "0.70"}, flags=ALL)
    W.tick(e, v, cl, 1)
    scored = [(D("0.02"), D("0.02"), ATP), (D("0.02"), D("0.02"), WTA)]
    e._brain_alloc["order"] = [NBA, CRICKET, WTA, ATP]   # a hostile order
    e.b.d["l5_brain"]["alloc"]["out"][ATP] = cl.t        # vetoed
    out = e._l5_alloc_apply(scored, e._brain_alloc, cl.t)
    assert [r[2] for r in out] == [WTA]       # a subset, re-ordered only
    # and a broken ranking falls back to the selector's own list
    monkeypatch.setattr(e, "_l5_brain_alloc",
                        lambda *a, **k: (_ for _ in ()).throw(TypeError()))
    e._brain_alloc["t"] = -1e18
    assert e.l5_brain_alloc(scored, {}) is scored
    assert e._brain_alloc["errors"] == 1


def test_flags_default_off_and_are_read_from_the_environment():
    import os
    src = open(M.__file__).read()
    assert 'os.getenv("PMUS_L5_BRAIN_ALLOC", "0").strip() == "1"' in src
    if os.getenv("PMUS_L5_BRAIN_ALLOC") is None:
        assert M.L5_BRAIN_ALLOC is False
    if os.getenv("PMUS_L5_BRAIN_ALLOC_OBSERVE_SELECT") is None:
        assert M.L5_BRAIN_ALLOC_OBSERVE_SELECT is False
    # acting needs all three: the selector hook says so in one place
    assert 'alloc_live = alloc_on and l5_act("alloc") and L5_BRAIN_ALLOC' \
        in src


def test_flags_off_never_reaches_the_allocation_code(monkeypatch, tmp_path):
    e, v, cl, w = W.build(monkeypatch, tmp_path, {TT: BOOK, ATP: BOOK},
                          {TT: "0.56", ATP: "0.56"}, flags=())

    def boom(*a, **k):
        raise AssertionError("allocation reached with the brain off")
    for name in ("l5_brain_alloc", "_l5_alloc_row", "l5_loss_room",
                 "_l5_alloc_plan_filter", "l5_brain_history",
                 "reward_ledger_slot_value"):
        monkeypatch.setattr(e, name, boom)
    W.tick(e, v, cl, 5)
    assert len(v.orders) == 8 and "l5_brain" not in e.b.d
    assert "_brain_alloc" not in e.__dict__ and "_brain_px" not in e.__dict__


def test_allocation_loop_time_is_small(monkeypatch, tmp_path):
    """Loop-time cost: one ranking of 3 holders and 16 candidates."""
    import time as _t
    books = {TT: BOOK, ATP: BOOK, WTA: BOOK}
    fairs = {TT: "0.56", ATP: "0.56", WTA: "0.56"}
    e, v, cl, w = W.build(monkeypatch, tmp_path, books, fairs,
                          flags=("brain",))
    W.tick(e, v, cl, 2)
    for i in range(16):
        s_ = "aec-nba-c%02d-d%02d-2026-11-30" % (i, i)
        w["fairs"][s_] = W.prob("0.57")
        v.books[s_] = BOOK
    n0 = e._brain_alloc["computed"]
    t0 = _t.perf_counter()
    W.tick(e, v, cl, 20)
    dt_ms = (_t.perf_counter() - t0) * 1000.0 / 20
    bm = e._brain_alloc
    n = bm["computed"] - n0
    assert n == 20 and bm["errors"] == 0 and bm["budget_overruns"] == 0
    assert bm["ms_max"] < 4 * M.L5_BRAIN_BUDGET_MS
    assert bm["ms_total"] / bm["computed"] < M.L5_BRAIN_BUDGET_MS
    assert dt_ms < 250.0                     # whole loop pass, 3 markets


# ------------------------------------- the live event of 30 Nov 18:38:12Z
JES = "aec-atp-jesflo-patalv-2026-11-30"     # live ATP
KEPT = "aec-wta-qqq-rrr-2026-11-30"          # another quoting market
INV = ["aec-nba-u%02d-v%02d-2026-11-30" % (i, i) for i in range(3)]
NEW = "aec-nhl-www-xxx-2026-11-30"           # a market waiting for a slot
WIDE, HIGH = (D("0.47"), D("0.53")), (D("0.60"), D("0.62"))


def _live_event(monkeypatch, tmp_path, flags, no_side_admissible=True):
    """All four YES ladder levels of one live ATP market fill in the same
    second (2 each at 0.47 / 0.46 / 0.45 / 0.44 = $3.64). Three other
    markets already carry one-sided inventory ($5.64), a fourth is quoting:
    campaign one-sided inventory becomes $9.28 and loss capacity about
    $1.0 of the $15 stop with resting bids counted."""
    e, v, cl, w = W.build(monkeypatch, tmp_path, {JES: WIDE, KEPT: HIGH},
                          {JES: "0.54", KEPT: "0.66"}, flags=flags, stop=15)
    _fast(monkeypatch)
    for s_ in INV:                           # no fair there: nothing quoted
        W.hold(e, v, s_, "YES", 4, "0.47", cl.t - 1800.0)
    W.tick(e, v, cl, 2)
    yes = sorted((i for i, o in v.orders.items() if o["slug"] == JES and
                  o["side"] == "YES" and o["open"]),
                 key=lambda i: -v.orders[i]["px"])
    assert [str(v.orders[i]["px"]) for i in yes] == ["0.47", "0.46", "0.45",
                                                    "0.44"]
    assert W.resting(v, JES) == [(JES, "YES", p, "2") for p in
                                 ("0.44", "0.45", "0.46", "0.47")]
    mark = len(v.orders)
    for i in yes:                            # ... all four, the same second
        W.fill(e, v, i)
    if no_side_admissible:
        w["fairs"][JES] = W.prob("0.50")     # the price came in
    w["fairs"][NEW] = W.prob("0.66")
    v.books[NEW] = HIGH                      # a new market wants a slot
    return e, v, cl, w, mark


def _after(v, mark):
    return [(o["slug"], o["side"], str(o["px"]))
            for o in list(v.orders.values())[mark:]]


def test_live_event_counts_one_observation_and_is_inventory_aware(
        monkeypatch, tmp_path, capsys):
    runs = {}
    for name, flags in (("D", ()), ("brain", ("brain",)), ("act", ALL)):
        d_ = tmp_path / name
        d_.mkdir()
        with monkeypatch.context() as mp:
            e, v, cl, w, mark = _live_event(mp, d_, flags)
            capsys.readouterr()
            rooms = []
            for _ in range(16):
                W.tick(e, v, cl, 1, 10.0)
                lr = e.l5_loss_room()
                rooms.append(lr["room"])
            e.report()
            cl.t += 400.0
            W.tick(e, v, cl, 2, 10.0)
            e.report()
            out = capsys.readouterr().out
            runs[name] = {
                "orders": _after(v, mark), "stream": (
                    W.stream(v)[0], sorted(W.stream(v)[1])),
                "refused": [r for r in _kinds(out, "place_refused_final_gate")],
                "active": sorted(e.active()), "rooms": rooms, "out": out,
                "pos": dict(e.b.m(JES)["pos"]),
                "learn": dict(e.__dict__.get("_brain_learn") or {}),
                "store": json.loads(json.dumps(e.b.d.get("l5_brain") or {})),
                "exposure": sum(e.b.unmatched_cost(s_)
                                for s_ in e.b.d["markets"]),
                "committed": e.rn1_campaign_exposure()["unmatched"]}
    D_, B_, A_ = runs["D"], runs["brain"], runs["act"]
    # the event itself, in every run: 8 contracts, $3.64, $9.28 in all
    for r in runs.values():
        assert r["pos"]["YES"] == "8"
        assert min(r["rooms"]) > 0           # the stop was never breached
    assert A_["exposure"] == D("9.28")
    assert D("0.9") < A_["rooms"][0] < D("1.2")       # ~ $1.1 of $15

    # (c) ACT / ALLOC off: logs only -- the same orders and cancels as D
    assert B_["stream"] == D_["stream"] and B_["active"] == D_["active"]

    # baseline D keeps trying: it replenishes the filled side and opens
    # the waiting market, and final_gate refuses those bids pass after pass
    d_ref = [r for r in D_["refused"]
             if "campaign_loss_stop_with_resting" in r["reason"]]
    assert len(d_ref) >= 20 and NEW in D_["active"]
    assert {r["slug"] for r in d_ref} >= {NEW, JES}
    assert (JES, "YES", "0.47") in D_["orders"]       # replenished once

    # (b) ACT + ALLOC: inventory-aware
    a_ref = [r for r in A_["refused"]
             if "campaign_loss_stop_with_resting" in r["reason"]]
    assert len(a_ref) == 0 < len(d_ref)               # no wasted attempts
    #   - the filled side is NOT replenished
    assert not any(s_ == JES and sd == "YES" for s_, sd, _p in A_["orders"])
    #   - the other side IS bid: admissible, and inside the pair cap
    no = [p for s_, sd, p in A_["orders"] if s_ == JES and sd == "NO"]
    assert no and all(D(p) + D("3.64") / 8 <= D("0.97") for p in no)
    assert sorted(no) == sorted(p for s_, sd, p in D_["orders"]
                                if s_ == JES and sd == "NO")
    #   - the market the stop would refuse anyway is not opened
    assert NEW not in A_["active"] and not any(
        s_ == NEW for s_, _sd, _p in A_["orders"])
    al = _kinds(A_["out"], "L5_BRAIN_ALLOCATION")
    assert any(NEW in a["vetoed_loss_stop"] for a in al)
    #   - it only ever LEFT OUT orders D sent: nothing new, nothing larger
    assert set(A_["orders"]) <= set(D_["orders"])
    #   - the score: inventory cost up, scarcity multiplier above 1
    jes = [r for a in al for r in a["incumbents"] + a["candidates"]
           if r["slug"] == JES and r.get("capital")]
    row = next(r for r in jes if (r.get("inventory") or {}).get(
        "pos", {}).get("YES") == "8")
    assert row["capital"]["loss_scarcity_multiplier"] > 4
    assert row["inventory_cost_usd_h"] > 0.05
    assert D(row["capital"]["worst_case_unpaired_usd"]) >= D("3.64")
    assert D("0") < D(row["capital"]["loss_room_usd"]) < D("1.2")
    assert any(a["loss_capacity"] and a["loss_capacity"]["fraction_left"]
               < 0.1 for a in al)
    dec = [d for d in _kinds(A_["out"], "L5_BRAIN_DECISION")
           if d["slug"] == JES and d.get("act")
           and d["act"].get("inventory_filter", {}).get("dropped")]
    assert dec and all(
        x[0] == "YES" and x[3] == "holds_this_side:loss_capacity_scarce"
        for d in dec for x in d["act"]["inventory_filter"]["dropped"])
    assert all(d["act"]["inventory_filter"]["applied"] for d in dec)
    # observe-only shows the same filter as "would", applied False
    shadow = [d for d in _kinds(B_["out"], "L5_BRAIN_DECISION")
              if d["slug"] == JES and d.get("act")
              and d["act"].get("inventory_filter", {}).get("dropped")]
    assert shadow and not any(d["act"]["inventory_filter"]["applied"]
                              for d in shadow)
    assert any(NEW in a["vetoed_loss_stop"] and not a["order_applied"]
               for a in _kinds(B_["out"], "L5_BRAIN_ALLOCATION"))

    # (a) four fills in one second = ONE effective observation
    for r in (B_, A_):
        assert r["learn"]["observations"] == 1
        assert r["learn"]["correlated_skipped"] == 3
        b = r["store"]["as"]["atp"]
        assert b["raw"] == 1 and b["raw_old"] == 0 and b["n"] == 1.0 \
            and b["n_cur"] == 1.0

    # (d) every hard gate as before: 2-lots only, the venue holds exactly
    # the book's orders, caps hold
    assert A_["committed"] <= D("20")
    assert all(D(str(o[4])) <= 2 for o in A_["stream"][0]
               if not o[0].startswith("h-"))         # h-: held from before


def test_live_event_other_side_only_when_admissible(monkeypatch, tmp_path,
                                                    capsys):
    """The fair did not move: the NO side fails the admission inequality.
    The brain adds nothing there either (it never overrides admission)."""
    e, v, cl, w, mark = _live_event(monkeypatch, tmp_path, ALL,
                                    no_side_admissible=False)
    W.tick(e, v, cl, 12, 10.0)
    assert not any(s_ == JES for s_, _sd, _p in _after(v, mark))
    q = [b for b in _kinds(capsys.readouterr().out, "BEST_BID_QUOTE")
         if b["slug"] == JES][-1]
    assert q["new"] == [] and q["why"]["brain"].startswith("act:")


# ----------------------------------------------- controller era (owner)
def _mo(e, slug, values, t0, era, gap=1000.0, h="120"):
    """Stored fills with their markout. era "ladder": the order carries
    the brain's tag; "earlier": an older controller's order."""
    mk = e.b.m(slug)
    mk["done"] = True
    base = len(mk.setdefault("markouts", []))
    for i, x in enumerate(values):
        oid = "%s-%d" % (era, base + i)
        mk["orders"][oid] = {"side": "YES", "px": "0.40", "qty": "2",
                             "filled": "2", "open": False,
                             "stage": "rn1_open", "placed_at": t0}
        if era == "ladder":
            mk["orders"][oid]["brain"] = "d1"
        mk["markouts"].append({
            "qty": "2", "side": "YES", "phase": "live", "px": "0.40",
            "order_id": oid, "t": t0 + (base + i) * gap,
            "h": {h: {"markout": x}}})
    return mk


@pytest.fixture
def era(monkeypatch, tmp_path):
    e, v, cl, w = W.build(monkeypatch, tmp_path, {ATP: BOOK}, {ATP: "0.56"},
                          flags=("brain",))
    monkeypatch.setattr(M, "L5_BRAIN_HALF_LIFE_S", 0.0)
    return e, v, cl


OLD = "aec-atp-old-game-2026-10-01"


def test_era_old_fills_alone_never_lower_the_adverse_selection_cost(era):
    e, v, cl = era
    prior = float(M.BEST_BID_AS_USD)
    # 300 fills of an EARLIER controller that all went our way
    _mo(e, OLD, [0.05] * 300, 1_000_000.0, "earlier")
    e._l5_brain_learn(cl.t)
    b = e.b.d["l5_brain"]["as"]["atp"]
    assert b["raw"] == 300 and b["raw_old"] == 300 and b["n_cur"] == 0
    assert b["n"] == pytest.approx(300 * M.L5_BRAIN_ERA_DISCOUNT)
    assert b["est"] == prior                 # 60 effective: still no move
    a = e.l5_brain_as_usd(ATP, 0)
    assert a["usd"] == prior and a["n_raw_earlier_era"] == 300
    assert a["n_eff_current_strategy"] == 0 and a["n_raw"] == 300
    # a hand-edited store cannot do it either
    b["est"] = prior / 2
    assert e.l5_brain_as_usd(ATP, 0)["usd"] == prior
    # the CURRENT strategy's own fills can (with its own sample)
    _mo(e, "aec-atp-new-game-2026-11-30", [0.05] * 60, cl.t - 70_000.0,
        "ladder")
    e._l5_brain_learn(cl.t)
    assert e.b.d["l5_brain"]["as"]["atp"]["n_cur"] == 60
    assert e.l5_brain_as_usd(ATP, 0)["usd"] < prior


def test_era_old_fills_raise_the_cost_only_at_their_discount(era,
                                                             monkeypatch):
    e, v, cl = era
    prior = float(M.BEST_BID_AS_USD)
    # 30 old fills that lost 12c: 6 effective observations, below MIN_N
    _mo(e, OLD, [-0.12] * 30, 1_000_000.0, "earlier")
    e._l5_brain_learn(cl.t)
    assert e.l5_brain_as_usd(ATP, 0)["usd"] == prior
    # 60 old fills: 12 effective -- used, with the weight of 12, not 60
    _mo(e, OLD, [-0.12] * 30, 1_000_000.0, "earlier")
    e._l5_brain_learn(cl.t)
    a = e.l5_brain_as_usd(ATP, 0)
    assert a["n_raw"] == 60 and a["n_eff"] == pytest.approx(12.0)
    assert a["weight"] == pytest.approx(12 / 42, abs=1e-3)
    shrunk = (30 * prior + 12 * 0.12) / 42
    assert prior < a["usd"] <= shrunk + 1e-6
    # the same 60 fills from the CURRENT strategy move it much further
    e2, v2, cl2, _w = W.build(monkeypatch, e.b.path.parent / "x",
                              {ATP: BOOK}, {ATP: "0.56"}, flags=("brain",)) \
        if (e.b.path.parent / "x").mkdir() is None else None
    monkeypatch.setattr(M, "L5_BRAIN_HALF_LIFE_S", 0.0)
    _mo(e2, "aec-atp-new-game-2026-11-30", [-0.12] * 60, cl2.t - 70_000.0,
        "ladder")
    e2._l5_brain_learn(cl2.t)
    full = e2.l5_brain_as_usd(ATP, 0)
    assert full["n_eff"] == 60 and full["usd"] > a["usd"] + 0.02


def test_era_mixing_weights_each_observation_by_its_era(era):
    e, v, cl = era
    _mo(e, OLD, [-0.10] * 50, 1_000_000.0, "earlier")
    _mo(e, "aec-atp-new-game-2026-11-30", [0.00] * 10, cl.t - 20_000.0,
        "ladder")
    e._l5_brain_learn(cl.t)
    b = e.b.d["l5_brain"]["as"]["atp|live"]
    d = M.L5_BRAIN_ERA_DISCOUNT
    assert b["raw"] == 60 and b["raw_old"] == 50
    assert b["n"] == pytest.approx(50 * d + 10) and b["n_cur"] == 10
    # weighted mean of the observed costs: 50 x d at +0.10, 10 at 0
    assert b["mean"] == pytest.approx(50 * d * 0.10 / (50 * d + 10),
                                      abs=1e-5)
    assert e._brain_learn["observations_earlier_era"] == 50
    # a fill at/after the era start in a market the ladder quoted is the
    # current strategy even without the brain's tag; before it, it is not
    mk = {"bb_logged": "x"}
    assert M.Engine._l5_era(mk, {}, M.L5_BRAIN_ERA_START + 1) == "ladder"
    assert M.Engine._l5_era(mk, {}, M.L5_BRAIN_ERA_START - 1) == "earlier"
    assert M.Engine._l5_era({}, {}, M.L5_BRAIN_ERA_START + 1) == "earlier"
    assert M.Engine._l5_era({}, {"brain": "d1"}, 0) == "ladder"


def test_era_recency_halves_older_evidence_when_new_evidence_arrives():
    kw = dict(k=30.0, min_n=8.0, step=1.0, lo=0.0, hi=1.0, down_min_n=40.0)
    b = None
    for i in range(10):
        b = AS.learn_update_era(b, 0.10, 0.01, w=1.0, current=True,
                                t=1000.0 + i, half_life_s=3600.0, **kw)
    assert b["n"] == pytest.approx(10.0, abs=0.01)
    # nothing decays while nothing arrives; one half-life later a new
    # observation finds the old evidence at half weight
    b2 = AS.learn_update_era(b, 0.00, 0.01, w=1.0, current=True,
                             t=1009.0 + 3600.0, half_life_s=3600.0, **kw)
    assert b2["n"] == pytest.approx(6.0, abs=0.01) and b2["raw"] == 11
    assert b2["mean"] == pytest.approx(0.10 * 5 / 6, abs=1e-3)
    assert AS.learn_clean_era(b, 0.01, 0.0, 1.0, 40.0)["n"] == b["n"]


def test_era_old_exposure_alone_never_raises_the_fill_rate(era, monkeypatch):
    e, v, cl = era
    prior = M.L5_BRAIN_FILL_PRIOR_PER_H
    led = e.b.d.setdefault("reward_ledger", {"periods": {}, "rows": {}})
    # an EARLIER record: 200 fills in 100 contract-hours (2 per hour)
    led["mk"] = {OLD: {"fills_c": 200.0, "rest_cs": 100 * 3600.0,
                       "t": M.L5_BRAIN_ERA_START - 86400.0}}
    f = e.l5_brain_fill_rate(ATP)
    assert f["est"] <= prior and f["exposure_contract_h_earlier_era"] == 100
    # it CAN lower it (an earlier record with no fills), at its discount
    led["mk"][OLD]["fills_c"] = 0.0
    low = e.l5_brain_fill_rate(ATP)["est"]
    assert low < prior
    assert low == pytest.approx(prior * 20 / (20 + 100 *
                                              M.L5_BRAIN_ERA_DISCOUNT))
    # the current strategy's own exposure does raise it
    led["mk"]["aec-atp-new-game-2026-11-30"] = {
        "fills_c": 40.0, "rest_cs": 20 * 3600.0,
        "t": M.L5_BRAIN_ERA_START + 60.0}
    assert e.l5_brain_fill_rate(ATP)["est"] > prior


def test_era_restart_dedup_and_one_off_rebuild_of_a_legacy_store(
        era, monkeypatch, capsys):
    e, v, cl = era
    _mo(e, OLD, [-0.12] * 60, 1_000_000.0, "earlier")
    _mo(e, "aec-atp-new-game-2026-11-30", [-0.02] * 5, cl.t - 9_000.0,
        "ladder")
    e._l5_brain_learn(cl.t)
    b0 = dict(e.b.d["l5_brain"]["as"]["atp"])
    e.b.save()
    e2 = M.Engine(v, M.Book(e.b.path))
    for _ in range(3):
        e2._l5_brain_learn(cl.t)             # replayed after a restart
    assert e2.b.d["l5_brain"]["as"]["atp"] == b0
    assert "L5_BRAIN_REBUILD" not in capsys.readouterr().out
    # a store written BEFORE eras (production 30 Nov 18:33Z: 152
    # observations ingested as if all were today's strategy): rebuilt once
    st = e2.b.d["l5_brain"]
    st.pop("era_v")
    st["as"] = {"atp": {"n": 65.0, "mean": 0.11, "est": 0.08, "t": 1}}
    e2._l5_brain_learn(cl.t)
    out = capsys.readouterr().out
    assert len(_kinds(out, "L5_BRAIN_REBUILD")) == 1
    assert e2.b.d["l5_brain"]["as"]["atp"] == b0 and st["era_v"] == 2
    e2._l5_brain_learn(cl.t)
    assert "L5_BRAIN_REBUILD" not in capsys.readouterr().out
    assert e2.b.d["l5_brain"]["as"]["atp"] == b0


def test_era_history_breakdown_and_raw_effective_n_are_reported(
        era, capsys):
    e, v, cl = era
    _mo(e, OLD, [-0.12] * 40, 1_000_000.0, "earlier")
    _mo(e, "aec-atp-new-game-2026-11-30", [-0.02] * 9, cl.t - 9_000.0,
        "ladder")
    W.hold(e, v, "aec-atp-s01-t01-2026-10-02", "YES", 2, "0.27", 1e6,
           brain=False, settle=0)
    capsys.readouterr()
    e.report()                               # heartbeat: learn + history
    out = capsys.readouterr().out
    h = _kinds(out, "L5_BRAIN_HISTORY")
    assert len(h) == 1
    by = h[0]["by_era"]
    assert by["earlier"]["fills"] == 40 and by["ladder"]["fills"] == 9
    assert by["earlier"]["mean_markout_usd"] == pytest.approx(-0.12)
    cells = {(c["era"], c["recency"], c["sport"], c["phase"], c["price"]):
             c for c in h[0]["cells"]}
    old = cells[("earlier", "older", "atp", "live", "35to65")]
    new = cells[("ladder", "24h", "atp", "live", "35to65")]
    assert old["fills"] == 40 and old["weight_per_observation"] == \
        M.L5_BRAIN_ERA_DISCOUNT and new["weight_per_observation"] == 1.0
    assert h[0]["settled_by_era_sport"]["earlier|atp"]["markets"] == 1
    assert h[0]["era"]["discount_earlier"] == M.L5_BRAIN_ERA_DISCOUNT
    # raw and effective n per bucket, in the heartbeat and the breakdown
    hb = _kinds(out, "heartbeat")[-1]["l5_brain"]
    bk = hb["buckets"]["atp"]
    assert bk == h[0]["buckets"]["atp"]
    assert bk["n_raw"] == 49 and bk["n_raw_earlier_era"] == 40
    assert bk["n_eff"] == pytest.approx(40 * M.L5_BRAIN_ERA_DISCOUNT + 9)
    assert bk["n_eff_current_strategy"] == 9 and bk["used"] is True
    assert hb["era"]["discount_earlier"] == M.L5_BRAIN_ERA_DISCOUNT
    e.report()                               # one-off: not logged again
    assert "L5_BRAIN_HISTORY" not in capsys.readouterr().out


# --------------------------------------------- ORDER_NOT_SENT: the reason
class Halt(RuntimeError):
    pass


def _refuse_before_send(e, v, monkeypatch):
    def place(slug, side, px, qty, stage, post_only=True):
        v.last_order_post = M.OrderPostWatch(object())   # POST never tried
        raise Halt("POST_ONLY_STALE_REFUSE: ask 0.48 <= px 0.48 "
                   "key=0123456789abcdef0123456789abcdef0123456789")
    v.last_order_post = None
    monkeypatch.setattr(v, "place", place)
    with pytest.raises(Halt):
        e.place(TT, "YES", D("0.48"), D("2"), "rn1_open")


def test_order_not_sent_carries_the_reason_when_the_brain_is_on(
        monkeypatch, tmp_path, capsys):
    e, v, cl, w = W.build(monkeypatch, tmp_path, {TT: BOOK}, {TT: "0.56"},
                          flags=("brain",))
    W.tick(e, v, cl, 1)
    capsys.readouterr()
    _refuse_before_send(e, v, monkeypatch)
    ln = _kinds(capsys.readouterr().out, "ORDER_NOT_SENT")
    assert len(ln) == 1 and ln[0]["err"] == "Halt" and \
        ln[0]["why"] == "failed_before_the_order_was_sent"
    assert ln[0]["err_msg"].startswith("POST_ONLY_STALE_REFUSE: ask 0.48")
    assert "0123456789abcdef" not in ln[0]["err_msg"] and \
        "<redacted>" in ln[0]["err_msg"] and len(ln[0]["err_msg"]) <= 200
    # a mandatory safety event of that market, in the brain's accounting
    assert ln[0]["cancel_class"] == "mandatory_safety"
    assert e._brain_not_sent["mandatory_safety"] == 1
    assert e._brain_not_sent["last"].startswith("Halt:POST_ONLY_STALE")
    assert e.b.d["l5_brain"]["alloc"]["mk"][TT]["mand"] == 1
    assert e.reserved_orders(TT) == []       # nothing left reserved
    assert e.l5_brain_brief()["not_sent"]["mandatory_safety"] == 1


def test_order_not_sent_is_unchanged_with_the_flags_off(monkeypatch,
                                                        tmp_path, capsys):
    e, v, cl, w = W.build(monkeypatch, tmp_path, {TT: BOOK}, {TT: "0.56"},
                          flags=())
    W.tick(e, v, cl, 1)
    capsys.readouterr()
    _refuse_before_send(e, v, monkeypatch)
    ln = _kinds(capsys.readouterr().out, "ORDER_NOT_SENT")
    assert len(ln) == 1 and set(ln[0]) == {
        "kind", "t", "slug", "side", "px", "qty", "stage", "why", "err",
        "label"}
    assert "_brain_not_sent" not in e.__dict__ and "l5_brain" not in e.b.d
