"""EXECUTOR-LEVEL integrated accumulation under the approved 15:00 configuration + L5_BTC5M_CAUSAL_LADDER=ON.

Drives the PRODUCTION runner (RUN.Session) -> Btc5mExecutor.step -> Win-Win seed proposer -> cheap ladder ->
_wholepos_ladder -> causal_ladder, against the simulated venue of tests/test_l5_btc5m_integrated_prod.py
(`prod_run`: package arm set + the deployed behavioural keys). Nothing in the decision path is replaced.
On top of the harness this file only: sets the integrated L5_BTC5M_* strategy switches of the approved
merged_1500 configuration that the harness does not already carry, makes resting maker bids fill when the
scripted book trades through them (`through`, a SIMULATED fill model), and scripts one partial fill, one fill
that races a cancel, one stale-book interval, and one venue-fee variant.

Offline, deterministic. Mechanism evidence only: never venue, fill, latency or profit evidence. No reward or
rebate is ever credited.
"""
from __future__ import annotations

import json
from decimal import Decimal as D

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_integrated_prod as IP
from tests import test_l5_btc5m_ww_open_taker as W
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401  (autouse: silence RUN.emit)

UP, DOWN = "UP", "DOWN"

#: integrated strategy switches of the approved merged_1500 configuration (names/values only; strategy and
#: limit flags, nothing identifying). The harness already carries the package arm set and the PROD keys.
INTEGRATED = {
    "L5_BTC5M_WINWIN_SEED": "ON",
    "L5_BTC5M_WINWIN_SEED_PARAMS": json.dumps({"phased": 2, "two_sided_open": True}),
    "L5_BTC5M_WHOLEPOS_SIZING": "ON",
    "L5_BTC5M_WHOLEPOS_SURPLUS": "ON",
    "L5_BTC5M_WHOLE_POSITION_REBALANCE": "ON",
    "L5_BTC5M_DYNAMIC_ACCUM": "ON",
    "L5_BTC5M_WW_CHEAP_LADDER": "ON",
    "L5_BTC5M_WW_LOT_COMPLEMENT_CEILING": "0.98",
    "L5_BTC5M_WW_COMPLETION_PAYOFF": "ACCUMULATION",
    "L5_BTC5M_WW_OPEN_TAKER_RECOVERY": "ON",
    "L5_BTC5M_WW_OPEN_TAKER_PAIR_CAP": "1.15",
    "L5_BTC5M_WW_OPEN_TAKER_MAX_LOSS_USD": "0.04",
    "L5_BTC5M_WW_OPEN_TAKER_WAIT_S": "30",
    "L5_BTC5M_WW_OPEN_TAKER_MOVE_TICKS": "20",
    "L5_BTC5M_WW_LOSS_OPEN_RETAIN_BUDGET_USD": "0.05",
    "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "1.20",
    "L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD": "0.40",
    "L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD": "0.50",
    "L5_BTC5M_TAKER_COMPLETION": "NO",
}
LADDER = dict(INTEGRATED, L5_BTC5M_CAUSAL_LADDER="ON")

#: Campaign F 15:00 opening shape, then THREE reversals of the heavy side
ROWS = [(0.0, "0.4000", "0.4100"), (8.0, "0.3700", "0.3800"), (15.9, "0.3300", "0.3400"),
        (22.6, "0.3100", "0.3200"), (30.5, "0.4600", "0.4700")] + [
    (float(t), b, a) for t, b, a in [
        (40, "0.40", "0.41"), (50, "0.32", "0.33"), (60, "0.25", "0.26"), (70, "0.22", "0.23"),
        (85, "0.40", "0.41"), (100, "0.60", "0.61"), (115, "0.76", "0.77"), (125, "0.80", "0.81"),
        (140, "0.60", "0.61"), (155, "0.42", "0.43"), (170, "0.28", "0.29"), (180, "0.24", "0.25"),
        (195, "0.45", "0.46"), (210, "0.65", "0.66"), (225, "0.78", "0.79"), (240, "0.70", "0.71")]]
LIMS = {"unmatched_usd": D("0.40"), "window_loss_usd": D("0.50"), "side_usd": D("1.20")}


def _d(x):
    return D(str(x))


def venue_book(sim):
    """INDEPENDENT reference ledger from the venue's own fills (qty, cost at the limit, per side)."""
    v = sim.venue
    q, c = {UP: D(0), DOWN: D(0)}, {UP: D(0), DOWN: D(0)}
    for oid, it in v.by_oid.items():
        f = _d(v.cum[oid])
        q[it["side"]] += f
        c[it["side"]] += f * _d(it["price"])
    return q, c


def payoffs(inv, fees):
    """Settlement payoff vector from EXECUTOR inventory, all-in (venue-reported fees counted once)."""
    spent = _d(inv[UP]["cost"]) + _d(inv[DOWN]["cost"]) + sum(fees.values(), D(0))
    return {UP: _d(inv[UP]["qty"]) - spent, DOWN: _d(inv[DOWN]["qty"]) - spent}


def recorder(sim, *, partial=None, race_after=None, stale=None, fee=None):
    """Wrap the REAL executor's step (nothing inside it) to snapshot state after every decision."""
    sim.trace, sim.race, sim.stale_sends, sim.partial = [], [], [], []
    v, ex = sim.venue, sim.ex
    sim.through = True
    if fee is not None:
        v.fee = fee
    if stale is not None:
        #: the step's book age comes from the authenticated stream snapshot (RUN.auth_priced_book)
        snap, (lo, hi) = v.ws_book.snapshot, stale

        def snapshot(slug):
            q = snap(slug)
            return dict(q, stream_age_s="30") if lo <= sim._t() < hi else q
        v.ws_book.snapshot = snapshot
    if race_after is not None:
        rc = v.cancel

        def cancel(oid, market_slug=None):
            if not sim.race and sim._t() >= race_after and v.by_oid[oid].get("post_only") is True \
                    and oid not in v.full:
                v.fill_on_cancel.add(oid)              # the fill beats the cancel
                sim.race.append((round(sim._t(), 1), oid, v.by_oid[oid]["side"],
                                 str(v.by_oid[oid]["price"]), str(v.by_oid[oid]["qty"])))
            return rc(oid, market_slug)
        v.cancel = cancel
    rstep = ex.step

    def step(*a, **k):
        n0 = len(v.sent)
        rep = rstep(*a, **k)
        inv = ex.inventory(IP.F.M0)
        fees = ex.fees_paid(IP.F.M0)
        live = ex.live_orders()
        pend = [(r["side"], _d(r["qty"]) - _d(r.get("filled_qty") or 0), _d(r["price"]), D(0))
                for r in live.values()]
        vq, vc = venue_book(sim)
        sim.trace.append({"t": round(sim._t(), 1), "inv": inv, "fees": fees, "pay": payoffs(inv, fees),
                          "vq": vq, "vc": vc, "sent": v.sent[n0:], "placed": rep.get("placed") or [],
                          "n_live": len(live), "pend": pend, "book_reason": rep.get("book_reason"),
                          "why": rep.get("why"),
                          "refused": [r.get("reason") for r in rep.get("refused") or []]})
        if stale is not None and stale[0] <= sim._t() < stale[1]:
            sim.stale_sends += v.sent[n0:]
        return rep
    ex.step = step
    if partial is not None:
        pt, pside, pq = partial

        def fill():
            for oid, it in v.by_oid.items():
                if it["side"] == pside and oid not in v.full and oid not in v.retired \
                        and it.get("post_only") is True and _d(v.cum[oid]) == 0:
                    v.fill(oid, D(pq))
                    sim.partial.append((oid, str(it["price"]), str(it["qty"]), pq))
                    return
        sim.clock.at.append((pt, fill))


def run(tmp_path, mp, env, **kw):
    return IP.prod_run(tmp_path, mp, ROWS, env, setup=lambda s: recorder(s, **kw))


def common_invariants(sim):
    """What binds in EVERY run: transport, reservation, exact-cancel, taker, caps, no hypothetical credit."""
    IP.invariants(sim, takers=1)            # live bound, reservation before POST, taker only after confirmed
    for s in W.takers(sim):                 # only the opening-recovery taker may ever cross
        assert s["reason"] == X.TAKER_OPEN_COMPLETE_REASON
    sent_ids = {s["client_order_id"] for s in sim.venue.sent}
    for row in sim.trace:
        for p in row["placed"]:             # every order reported placed reached the simulated transport
            assert p.get("client_order_id") in sent_ids, p
        for s_ in (UP, DOWN):               # never a hypothetical fill: executor <= the venue's own fills
            assert _d(row["inv"][s_]["qty"]) <= row["vq"][s_]
        #: every still-executable order is reserved: filled + outstanding, any subset, inside the limits
        q = {s_: _d(row["inv"][s_]["qty"]) for s_ in (UP, DOWN)}
        c = {s_: _d(row["inv"][s_]["cost"]) for s_ in (UP, DOWN)}
        assert WW.subset_risk(q, c, row["pend"], LIMS)["ok"], row
        assert max(c.values()) <= D("1.20") and row["n_live"] <= 2
    owned = {r.get("venue_order_id") for r in sim.ex._ledger["orders"].values()}
    assert sim.venue.cancelled and all(oid in owned for oid, _ in sim.venue.cancelled)   # exact ids only
    end = sim.trace[-1]                     # terminal states reconciled: executor == venue exactly
    for s_ in (UP, DOWN):
        assert _d(end["inv"][s_]["qty"]) == end["vq"][s_]
        assert _d(end["inv"][s_]["cost"]) == end["vc"][s_]


def heavy_flips(sim):
    nz = []
    for r in sim.trace:
        d = _d(r["inv"][UP]["qty"]) - _d(r["inv"][DOWN]["qty"])
        if d != 0:
            nz.append(d > 0)
    return sum(1 for a, b in zip(nz, nz[1:]) if a != b)


def fill_events(sim):
    """(t, qty UP, qty DOWN, payoff_if_up, payoff_if_down) at every decision where executor inventory changed."""
    out, last = [], None
    for r in sim.trace:
        k = (_d(r["inv"][UP]["qty"]), _d(r["inv"][DOWN]["qty"]))
        if k != last:
            out.append((r["t"], str(k[0]), str(k[1]), str(r["pay"][UP]), str(r["pay"][DOWN])))
            last = k
    return out


def causal_docs(sim):
    """Step events (the session attaches the executor's Win-Win trace) whose sized rungs the causal
    ladder audited."""
    return [s for s in IP.steps(sim) if ((((s.get("winwin_dyn") or {}).get("cheap_ladder") or {})
                                          .get("wholepos_sizing") or {}).get("causal_ladder"))]


# =====================================================================================================
def test_paired_open_reversals_partial_and_raced_cancel_causal_ladder_on(tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, LADDER, partial=(42.0, UP, "0.02"), race_after=75.0)
    print("\nFILL_EVENTS", fill_events(sim))
    print("RACE", sim.race, "PARTIAL", sim.partial, "FLIPS", heavy_flips(sim))
    print("SENT", [(s["side"], str(s["price"]), str(s["qty"]), s["post_only"]) for s in sim.venue.sent])
    common_invariants(sim)
    ev = fill_events(sim)
    # paired opening: both seed legs maker at the Campaign F prices; pair 0.89 -> +0.055 / +0.055
    assert {(s["side"], _d(s["price"]), _d(s["qty"]), s["post_only"]) for s in sim.venue.sent[:2]} == {
        (UP, D("0.35"), D("0.50"), True), (DOWN, D("0.54"), D("0.50"), True)}
    opened = next(e for e in ev if e[1] == e[2] == "0.50")
    assert _d(opened[3]) == _d(opened[4]) == D("0.055")
    # payoff vector equals the independent venue ledger whenever both agree on quantity (fees 0)
    for r in sim.trace:
        assert sum(r["fees"].values(), D(0)) == 0
        if all(r["vq"][s_] == _d(r["inv"][s_]["qty"]) for s_ in (UP, DOWN)):
            spent = r["vc"][UP] + r["vc"][DOWN]
            assert (r["pay"][UP], r["pay"][DOWN]) == (r["vq"][UP] - spent, r["vq"][DOWN] - spent)
    # partial fill: booked, the remainder stayed working and completed later on the same single row
    (oid, _px, q_all, _q), = sim.partial
    rows = [r for r in sim.ex._ledger["orders"].values() if r.get("venue_order_id") == oid]
    assert len(rows) == 1 and _d(rows[0]["filled_qty"]) == _d(q_all)
    part_seen = [r for r in sim.trace if D(0) < _d(rows[0]["qty"]) and any(
        p[0] == rows[0]["side"] and p[1] == _d(q_all) - D(_q) for p in r["pend"])]
    assert part_seen, "the working remainder after the partial was not reserved"
    # the fill that raced the cancel is booked once, never doubled
    (_t, race_oid, _s, _p, rq), = sim.race
    rr = [r for r in sim.ex._ledger["orders"].values() if r.get("venue_order_id") == race_oid]
    assert len(rr) == 1 and _d(rr[0]["filled_qty"]) == _d(rq)
    # falling-side accumulation (rungs) and complements on both sides reached the transport
    small = [s for s in sim.venue.sent if s["post_only"] and _d(s["qty"]) < D("0.5")]
    assert len(small) >= 8 and {s["side"] for s in small} == {UP, DOWN}
    # >= 2 heavy-side reversals; renewed accumulation after Win-Win
    assert heavy_flips(sim) >= 2, ev
    ww_t = next(e[0] for e in ev if _d(e[3]) > 0 and _d(e[4]) > 0)
    assert len([e for e in ev if e[0] > ww_t]) >= 4
    assert causal_docs(sim)                 # the causal ladder audited sized rungs on the live path
    end = sim.trace[-1]
    assert end["pay"][UP] > 0 and end["pay"][DOWN] > 0


def test_exact_payoff_path_causal_ladder_on(tmp_path, monkeypatch):
    """The exact payoff vector after each inventory change on the clean reversal path (no partial / race)."""
    sim = run(tmp_path, monkeypatch, LADDER)
    print("\nEXACT", fill_events(sim))
    common_invariants(sim)
    assert fill_events(sim) == EXACT_LADDER_ON


#: (t, qty UP, qty DOWN, payoff_if_up, payoff_if_down) after each inventory change, fees 0
EXACT_LADDER_ON = [
    (0.0, "0", "0", "0", "0"),
    (20.0, "0.50", "0", "0.3250", "-0.1750"),       # UP opening leg 0.50 @ 0.35
    (35.0, "0.50", "0.50", "0.0550", "0.0550"),     # DOWN leg 0.50 @ 0.54: pair 0.89, Win-Win
    (60.0, "0.55", "0.50", "0.0905", "0.0405"),     # falling-side UP rung 0.05 @ 0.29
    (70.0, "0.60", "0.50", "0.1285", "0.0285"),     # UP rung 0.05 @ 0.24 (UP heavy)
    (100.0, "0.60", "0.60", "0.0695", "0.0695"),    # DOWN complement(s) on the rise: rebalanced
    (115.0, "0.60", "0.68", "0.0383", "0.1183"),    # DOWN rung: heavy side flips to DOWN
    (140.0, "0.68", "0.68", "0.0695", "0.0695"),    # UP complement: rebalanced
    (170.0, "0.74", "0.68", "0.1115", "0.0515"),    # UP rung on the second fall: flips to UP
    (180.0, "0.80", "0.68", "0.1565", "0.0365"),    # UP rung
    (210.0, "0.80", "0.80", "0.0917", "0.0917"),    # DOWN complement: Win-Win +0.0917 both
]


def test_stale_book_refuses_every_submission(tmp_path, monkeypatch):
    """Book older than the freshness limit for 85-100 s: nothing is sent in that interval."""
    fresh = run(tmp_path / "fresh", monkeypatch, LADDER)
    sim = run(tmp_path / "stale", monkeypatch, LADDER, stale=(85.0, 100.0))
    common_invariants(sim)
    assert [r for r in fresh.trace if 85.0 <= r["t"] < 100.0 and r["sent"]], "fresh path sends nothing there"
    st = [r for r in sim.trace if 85.0 <= r["t"] < 100.0]
    print("\nSTALE", [(r["t"], r["book_reason"], r["why"], r["refused"]) for r in st])
    assert st and sim.stale_sends == [] and all(r["sent"] == [] for r in st)
    assert all(r["why"] == "BOOK_UNUSABLE" for r in st)


def test_side_cap_refuses_adds(tmp_path, monkeypatch):
    """Limit refusal: per-side cap tightened to 0.30 USD. No reached state ever exceeds it."""
    base = run(tmp_path / "base", monkeypatch, LADDER)
    sim = run(tmp_path / "cap", monkeypatch, dict(LADDER, L5_BTC5M_STRADDLE_MAX_SIDE_USD="0.30"))
    print("\nCAP_SENT", [(s["side"], str(s["price"]), str(s["qty"])) for s in sim.venue.sent])
    print("CAP_EVENTS", fill_events(sim))
    IP.invariants(sim, takers=1)
    for r in sim.trace:
        q = {s_: _d(r["inv"][s_]["qty"]) for s_ in (UP, DOWN)}
        c = {s_: _d(r["inv"][s_]["cost"]) for s_ in (UP, DOWN)}
        assert max(c.values()) <= D("0.30")
        assert WW.subset_risk(q, c, r["pend"], dict(LIMS, side_usd=D("0.30")))["ok"]
    assert len(sim.venue.sent) < len(base.venue.sent)


def test_control_causal_ladder_unset_records_behaviour(tmp_path, monkeypatch):
    """Same harness, L5_BTC5M_CAUSAL_LADDER unset: runs, every invariant binds; the difference is recorded."""
    off = run(tmp_path / "off", monkeypatch, INTEGRATED)
    on = run(tmp_path / "on", monkeypatch, LADDER)
    print("\nCONTROL_OFF", fill_events(off))
    print("CONTROL_ON ", fill_events(on))
    print("CONTROL_SENT off=%d on=%d" % (len(off.venue.sent), len(on.venue.sent)))
    common_invariants(off)
    assert not causal_docs(off) and causal_docs(on)


def test_venue_fees_are_counted_once_in_the_payoff_vector(tmp_path, monkeypatch):
    """A venue-reported commission per filled order is subtracted from both payoffs exactly once."""
    sim = run(tmp_path, monkeypatch, LADDER, fee="0.001")
    end = sim.trace[-1]
    n_filled = sum(1 for r in sim.ex._ledger["orders"].values() if _d(r.get("filled_qty") or 0) > 0)
    print("\nFEES", n_filled, {k: str(v) for k, v in end["fees"].items()}, {k: str(v) for k, v in end["pay"].items()})
    assert sum(end["fees"].values(), D(0)) == D("0.001") * n_filled
    spent = end["vc"][UP] + end["vc"][DOWN] + D("0.001") * n_filled
    assert _d(end["inv"][UP]["cost"]) + _d(end["inv"][DOWN]["cost"]) == end["vc"][UP] + end["vc"][DOWN]
    assert (end["pay"][UP], end["pay"][DOWN]) == (end["vq"][UP] - spent, end["vq"][DOWN] - spent)

