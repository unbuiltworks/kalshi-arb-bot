"""release-next: own pending settlement vs the reserve allowlist, judged on
the EXACT live publisher rows of 2026-12-12 (publisher 4ffc5306,
src/l5_account_journal.py RECENT_UNBOOKED_WORST_CASE /
SETTLEMENT_UNKNOWN_WORST_CASE), plus the five required properties and the
combined production runner + executor + simulated venue verification with
two-sided on and off. Offline and deterministic."""
import datetime as dt
import importlib
import json
from decimal import Decimal as D

import pytest

from src import l5_account_snapshot as SNAP
from src import l5_arm_reserve_allowlist as RA
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R

import test_l5_arm_reserve_allowlist as TA
import test_l5_btc5m_runner as TR

UTC = dt.timezone.utc

# ------------------------------------------------ the live rows, verbatim
ROW_0150 = {"kind": "RESERVE", "market": "cpc-btc-updown-5m-2026-11-16-0150z",
            "category": "cpc-btc-updown-5m", "usd": "-0.16000000",
            "reason": "SETTLEMENT_UNKNOWN_WORST_CASE", "up_qty": "0",
            "dn_qty": "2.0000", "cost": "0.16000000", "fees": "0.0000",
            "evidence_sha256": "5274b79845dcb8084fa7a50670a35e3b96639bc8"
                               "fd69ad742948cad86065cfe7"}
M1940 = "cpc-btc-updown-5m-2026-12-12-1940z"
ROW_1940 = {"kind": "RESERVE", "market": M1940,
            "category": "cpc-btc-updown-5m", "usd": "-0.39980000",
            "reason": "RECENT_UNBOOKED_WORST_CASE", "up_qty": "0",
            "dn_qty": "1.4400", "cost": "0.39980000", "fees": "0.0000"}
M1955 = "cpc-btc-updown-5m-2026-12-12-1955z"
ROW_1955 = {"market": M1955, "usd": "-0.17500000",
            "reason": "RECENT_UNBOOKED_WORST_CASE", "up_qty": "0.5000",
            "dn_qty": "0", "cost": "0.17500000", "fees": "0.0000"}
T_1940 = dt.datetime(2026, 12, 12, 19, 43, 25, tzinfo=UTC)   # seq 1235
T_1955 = dt.datetime(2026, 12, 12, 19, 55, 52, tzinfo=UTC)   # seq 1330
T_AFTER = dt.datetime(2026, 12, 12, 19, 45, 29, tzinfo=UTC)

assert ROW_0150["market"] == TA.MKT and ROW_0150["evidence_sha256"] == TA.EVID


def lane_worst(row, open_usd="0"):
    """The lane's own worst case for the same holdings (cost + fees -
    min payoff + open unfilled notional), as own_pending_reserve_context
    computes it from the ledger."""
    up, dn = D(row["up_qty"]), D(row["dn_qty"])
    return str(D(row["cost"]) + D(row["fees"]) - min(up, dn) + D(open_usd))


def snap(rows, now, *, unresolved=None, by_reason=None, items=None):
    tot = sum((D(r["usd"]) for r in rows), D(0))
    br = {}
    for r in rows:
        b = br.setdefault(r["reason"].split(":")[0], {"n": 0, "usd": D(0)})
        b["n"] += 1
        b["usd"] += D(r["usd"])
    br = {k: {"n": v["n"], "usd": str(v["usd"])} for k, v in br.items()}
    d = TA.snapshot(rows=[dict(r) for r in rows],
                    reserve=str(tot) if unresolved is None else unresolved,
                    by_reason=br if by_reason is None else by_reason,
                    items=items, now=now)
    return d


def check(rows, lane, now, **kw):
    e = TA.env()
    return RA.check(SNAP.find(snap(rows, now, **kw)), now=now,
                    campaign_id=e[RA.CAMPAIGN_ENV], env=e, own_pending=lane)


def classes(out):
    return {c["market"]: (c["class"], c.get("why"))
            for c in out["classification"]}


@pytest.fixture(autouse=True)
def _fresh_log_state():
    R._RESERVE_CLS_LAST["sig"] = None
    yield
    R._RESERVE_CLS_LAST["sig"] = None


# ------------------------------------------------------ the live fixtures

def test_live_1940z_mid_window_unbooked_is_own_pending():
    rows = [ROW_1940, ROW_0150]
    strict = check(rows, None, T_1940)
    assert strict["reason"] == "RESERVE_ALLOWLIST:ITEM_COUNT_MISMATCH"
    assert (strict["allowlist_items"], strict["snapshot_items"]) == (1, 2)
    out = check(rows, {M1940: {"worst_case_usd": lane_worst(ROW_1940)}},
                T_1940)
    assert out["ok"] is True, out
    assert classes(out)[M1940] == ("OWN_PENDING_SETTLEMENT", None)
    assert classes(out)[TA.MKT] == ("ALLOWLISTED_HISTORICAL", None)
    # the full row amount stays in every total
    assert out["own_pending_usd"] == "-0.39980000"
    assert out["total_usd"] == "-0.16"


def test_live_1955z_52s_into_window_is_own_pending():
    out = check([ROW_1955, ROW_0150],
                {M1955: {"worst_case_usd": lane_worst(ROW_1955)}}, T_1955)
    assert out["ok"] is True, out
    assert out["own_pending_usd"] == "-0.17500000"


def test_live_after_settlement_single_item_ok_without_context():
    out = check([ROW_0150], None, T_AFTER)
    assert out["ok"] is True and out["total_usd"] == "-0.16"


def test_tolerance_classifies_only_and_never_moves_an_amount():
    w = D(lane_worst(ROW_1940))
    for lane_w, ok in ((w - D("0.01"), True), (w - D("0.0101"), False)):
        out = check([ROW_1940, ROW_0150],
                    {M1940: {"worst_case_usd": str(lane_w)}}, T_1940)
        assert out["ok"] is ok, (lane_w, out)
        if ok:
            # the row's full amount, not amount - tolerance, is reserved
            assert D(out["own_pending_usd"]) == D(ROW_1940["usd"])
        else:
            assert classes(out)[M1940][1] == "RESERVE_EXCEEDS_OWN_WORST_CASE"


def test_open_order_unfilled_notional_counts_toward_lane_worst_case():
    # a 1940z row bigger than the filled worst case is still own pending
    # while the lane's open order bounds it
    big = dict(ROW_1940, usd="-0.59980000")
    lane = {M1940: {"worst_case_usd": lane_worst(ROW_1940, "0.20")}}
    assert check([big, ROW_0150], lane, T_1940)["ok"] is True
    lane = {M1940: {"worst_case_usd": lane_worst(ROW_1940)}}
    assert check([big, ROW_0150], lane, T_1940)["ok"] is False


# --------------------------------------- property 1: aggregate reservation

M1950 = "cpc-btc-updown-5m-2026-12-12-1950z"
ROW_1950 = dict(ROW_1940, market=M1950, usd="-0.25000000", cost="0.25000000",
                dn_qty="1.0000")
TWO_OWN = {M1950: {"worst_case_usd": lane_worst(ROW_1950)},
           M1955: {"worst_case_usd": lane_worst(ROW_1955)}}
ROWS3 = [ROW_1950, ROW_1955, ROW_0150]


def test_p1_two_own_pending_plus_0150_fully_reserved_in_aggregate():
    out = check(ROWS3, TWO_OWN, T_1955)
    assert out["ok"] is True, out
    assert out["own_pending_markets"] == [M1950, M1955]
    full = D("-0.16") + D("-0.25") + D("-0.175")
    assert D(out["total_usd"]) + D(out["own_pending_usd"]) == full
    # publisher headroom identities are evaluated on the FULL reserve
    d = snap(ROWS3, T_1955)
    v = SNAP.evaluate(d, now=T_1955, max_age_s=R.RISK_MAX_AGE_S)
    assert v["ok"] is True, v
    s = SNAP.find(d)
    assert D(s["reserve"]["unresolved_usd"]) == full
    assert D(s["conservative"]["lifetime_usd"]) == D("-70") + full
    assert D(s["headroom"]["lifetime_usd"]) == D("100") - 70 + full


def _risk(mp, rows, own_pending, now=None):
    for k, v in TA._tr_env().items():
        mp.setenv(k, v)
    now = now or TR.NOW
    d = TR.risk_doc()
    d["account_risk"][SNAP.BLOCK_KEY] = snap(rows, now)["account_risk"][
        SNAP.BLOCK_KEY]
    return R.account_risk(url="http://15m/registry", now=now,
                          own_unaccounted=D(0), fetch=lambda u: d,
                          own_pending=own_pending)


# TR.NOW-relative own windows: one closed 30 s ago, one open now
TA_ = "cpc-btc-updown-5m-2026-11-12-1455z"
TB_ = "cpc-btc-updown-5m-2026-11-12-1500z"


def test_p1_account_risk_room_campaign_daily_unchanged(monkeypatch):
    rows = [dict(TA.ROW_OLD), dict(ROW_1950, market=TA_),
            dict(ROW_1955, market=TB_)]
    lane = {TA_: {"worst_case_usd": "0.25"}, TB_: {"worst_case_usd": "0.175"}}
    got = _risk(monkeypatch, rows, lambda: lane)
    assert got["ok"] is True, got
    # baseline: the same account with only the pinned item reserved
    base = _risk(monkeypatch, [dict(TA.ROW_OLD)], None)
    assert base["ok"] is True, base
    for k in base:
        if k not in ("reserve_allowlist",):
            assert got[k] == base[k], k
    assert set(got["reserve_allowlist"]["own_pending_markets"]) == {TA_, TB_}


class LedgerEx:
    """Minimal executor view: a ledger with two pending windows."""

    def __init__(self, legs, open_orders=()):
        self.legs = legs
        self._ledger = {"orders": {}}
        for i, (m, qty, px) in enumerate(open_orders):
            self._ledger["orders"]["o%d" % i] = {
                "market": m, "state": X.LIVE, "qty": qty, "filled_qty": "0",
                "price": px}

    def pending_settlement(self):
        return sorted(self.legs)

    def inventory(self, m):
        up, dn, cu, cd = self.legs[m]
        return {C.UP: {"qty": D(up), "cost": D(cu)},
                C.DOWN: {"qty": D(dn), "cost": D(cd)}}

    def fees_paid(self, m):
        return {C.UP: D(0)}


def test_p1_context_two_pending_each_at_full_worst_case(monkeypatch):
    from src import l5_behaviour_probe as PROBE
    monkeypatch.setenv(PROBE.CAMPAIGN_DOC_ENV, "{}")
    monkeypatch.setenv(R.NOT_THIS_LANE_ENV, "")
    ex = LedgerEx({M1950: ("0", "1", "0", "0.25"),
                   M1955: ("0.5", "0", "0.175", "0")},
                  open_orders=[(M1955, "1", "0.30")])
    got = R.own_pending_reserve_context(ex, T_1955, covers=lambda m, n: True)
    assert {m: v["worst_case_usd"] for m, v in got.items()} == \
        {M1950: "0.25", M1955: "0.475"}


def test_context_lists_open_order_market_before_ledger_books_fill(
        monkeypatch):
    """The venue can report our fill (and the publisher reserve it) before
    the ledger books it: an open order's market is listed at its full
    unfilled notional."""
    from src import l5_behaviour_probe as PROBE
    monkeypatch.setenv(PROBE.CAMPAIGN_DOC_ENV, "{}")
    monkeypatch.setenv(R.NOT_THIS_LANE_ENV, "")

    class Ex(LedgerEx):
        def inventory(self, m):
            return {C.UP: {"qty": D(0), "cost": D(0)},
                    C.DOWN: {"qty": D(0), "cost": D(0)}}

    ex = Ex({}, open_orders=[(M1940, "1.44", "0.28")])
    got = R.own_pending_reserve_context(ex, T_1940, covers=lambda m, n: True)
    assert {m: v["worst_case_usd"] for m, v in got.items()} == \
        {M1940: "0.4032"}
    assert check([ROW_1940, ROW_0150], got, T_1940)["ok"] is True


# ------------------------------------- property 2: no double exclusion

def test_p2_duplicate_market_rows_cannot_both_be_excluded():
    dup = [ROW_1940, dict(ROW_1940), ROW_0150]
    out = check(dup, {M1940: {"worst_case_usd": "1"}}, T_1940)
    assert out["ok"] is False
    whys = [c.get("why") for c in out["classification"]]
    assert "DUPLICATE" in whys


def test_p2_excluded_row_must_still_sum_into_unresolved_and_by_reason():
    lane = {M1940: {"worst_case_usd": lane_worst(ROW_1940)}}
    # a publisher total that dropped the own row -> mismatch
    out = check([ROW_1940, ROW_0150], lane, T_1940, unresolved="-0.16")
    assert out["ok"] is False
    assert out["reason"] == "RESERVE_ALLOWLIST:RESERVE_TOTAL_MISMATCH"
    # by_reason without the own row's bucket -> mismatch
    out = check([ROW_1940, ROW_0150], lane, T_1940, by_reason={
        "SETTLEMENT_UNKNOWN_WORST_CASE": {"n": 1, "usd": "-0.16"}})
    assert out["ok"] is False
    assert out["reason"] == "RESERVE_ALLOWLIST:BY_REASON_MISMATCH"
    # by_reason count without the own row -> mismatch
    out = check([ROW_1940, ROW_0150], lane, T_1940, by_reason={
        "SETTLEMENT_UNKNOWN_WORST_CASE": {"n": 1, "usd": "-0.16"},
        "RECENT_UNBOOKED_WORST_CASE": {"n": 0, "usd": "-0.39980000"}})
    assert out["reason"] == "RESERVE_ALLOWLIST:BY_REASON_MISMATCH"


def test_p2_own_row_cannot_replace_the_allowlisted_row():
    # the pinned item missing while an own row is present still fails
    out = check([ROW_1940], {M1940: {"worst_case_usd": "1"}}, T_1940)
    assert out["ok"] is False


# ----------------------- property 3: durable, restart-independent timeout

def test_p3_timeout_anchored_to_slug_window_close_survives_restart():
    lane = {M1940: {"worst_case_usd": lane_worst(ROW_1940)}}
    close = dt.datetime(2026, 12, 12, 19, 45, tzinfo=UTC)
    ok_t = close + dt.timedelta(seconds=599)
    late = close + dt.timedelta(seconds=601)
    assert check([ROW_1940, ROW_0150], lane, ok_t)["ok"] is True
    # simulated process restart: module state reloaded, nothing persisted
    importlib.reload(RA)
    R._RESERVE_CLS_LAST["sig"] = None
    assert check([ROW_1940, ROW_0150], lane, ok_t)["ok"] is True
    out = check([ROW_1940, ROW_0150], lane, late)
    assert out["ok"] is False and classes(out)[M1940][1] == "PAST_GRACE"
    assert RA.OWN_PENDING_GRACE_S == 600.0
    assert RA.OWN_PENDING_TOLERANCE_USD == D("0.01")


# --------------------------------------- property 4: negatives fail closed

@pytest.mark.parametrize("rows,lane,now,why", [
    # overdue: 1940z closed 19:45, checked 19:55:52
    ([ROW_1940, ROW_0150], {M1940: {"worst_case_usd": "0.3998"}}, T_1955,
     "PAST_GRACE"),
    # unknown / non-campaign / foreign: not in the lane's context
    ([ROW_1940, ROW_0150], {}, T_1940, "NOT_OWN_PENDING_CAMPAIGN_MARKET"),
    # mismatched: usd beyond lane worst case + 0.01
    ([ROW_1940, ROW_0150], {M1940: {"worst_case_usd": "0.38"}}, T_1940,
     "RESERVE_EXCEEDS_OWN_WORST_CASE"),
    # unreadable usd
    ([dict(ROW_1940, usd="n/a"), ROW_0150],
     {M1940: {"worst_case_usd": "1"}}, T_1940, "UNREADABLE"),
    # unreadable worst case
    ([ROW_1940, ROW_0150], {M1940: {"worst_case_usd": "x"}}, T_1940,
     "OWN_WORST_CASE_UNREADABLE"),
    # a positive "reserve"
    ([dict(ROW_1940, usd="0.10"), ROW_0150],
     {M1940: {"worst_case_usd": "1"}}, T_1940, "USD_NOT_NEGATIVE"),
    # not-yet-open window
    ([dict(ROW_1955), ROW_0150], {M1955: {"worst_case_usd": "1"}}, T_1940,
     "WINDOW_NOT_OPEN"),
])
def test_p4_negatives_block(rows, lane, now, why):
    if why == "UNREADABLE":
        rows = [dict(ROW_1940, usd="-0.39980000"), ROW_0150]
        d = snap(rows, now)
        s = dict(SNAP.find(d))
        s["reserve"] = dict(s["reserve"], largest=[
            dict(ROW_1940, usd="n/a"), dict(ROW_0150)])
        s = SNAP.seal({k: v for k, v in s.items() if k != SNAP.HASH_KEY})
        out = RA.check(s, now=now, campaign_id=TA.CID, env=TA.env(),
                       own_pending=lane)
    else:
        out = check(rows, lane, now)
    assert out["ok"] is False, out
    assert classes(out)[rows[0]["market"]][1] == why


def test_p4_foreign_and_non_campaign_excluded_from_context(monkeypatch):
    from src import l5_behaviour_probe as PROBE
    monkeypatch.setenv(PROBE.CAMPAIGN_DOC_ENV, "{}")
    ex = LedgerEx({M1940: ("0", "1.44", "0", "0.3998")})
    monkeypatch.setenv(R.NOT_THIS_LANE_ENV, M1940)
    assert R.own_pending_reserve_context(
        ex, T_1940, covers=lambda m, n: True) == {}
    monkeypatch.setenv(R.NOT_THIS_LANE_ENV, "")
    assert R.own_pending_reserve_context(
        ex, T_1940, covers=lambda m, n: False) == {}


def test_p4_pin_and_campaign_mismatch_block():
    lane = {M1940: {"worst_case_usd": "1"}}
    d = SNAP.find(snap([ROW_1940, ROW_0150], T_1940))
    out = RA.check(d, now=T_1940, campaign_id=TA.CID,
                   env=TA.env(pin="0" * 64), own_pending=lane)
    assert out["reason"] == "RESERVE_ALLOWLIST:PIN_MISMATCH"
    out = RA.check(d, now=T_1940, campaign_id="other",
                   env=TA.env(cid="other"), own_pending=lane)
    assert out["reason"] == "RESERVE_ALLOWLIST:WRONG_CAMPAIGN"


# ------------------------------------- property 5: transitions-only logging

def test_p5_logs_only_state_transitions(monkeypatch, capsys):
    tag = "L5_BTC5M_RESERVE_CLASSIFICATION"
    own = [dict(TA.ROW_OLD), dict(ROW_1955, market=TB_)]
    lane = lambda: {TB_: {"worst_case_usd": "0.175"}}   # noqa: E731

    def n_logs():
        return capsys.readouterr().out.count(tag)

    _risk(monkeypatch, own, lane)
    assert n_logs() == 1                      # first sight
    for _ in range(5):
        _risk(monkeypatch, own, lane)
    assert n_logs() == 0                      # identical checks: silent
    # the amount changes (another fill), class unchanged: silent
    _risk(monkeypatch, [dict(TA.ROW_OLD),
                        dict(ROW_1955, market=TB_, usd="-0.10000000")], lane)
    assert n_logs() == 0
    # classification changes (no longer own) -> one line
    _risk(monkeypatch, own, lambda: {})
    _risk(monkeypatch, own, lambda: {})
    assert n_logs() == 1
    # the own row disappears -> one line
    _risk(monkeypatch, [dict(TA.ROW_OLD)], lane)
    _risk(monkeypatch, [dict(TA.ROW_OLD)], lane)
    assert n_logs() == 1


# ------------- combined: production runner + executor + simulated venue

def _sim(tmp_path, mp, params, settle_after=None, path=None):
    import test_l5_btc5m_winwin_live_fix2 as F
    sim = F.Sim(tmp_path, mp, path or F.oscillating, settle_px="1",
                extra_env={
        "L5_BTC5M_WINWIN_SEED_PARAMS": params,
        "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "1.20"})
    if settle_after is not None:
        sim.venue.settle_after_s = settle_after
    a = TA.allowlist(campaign_id=F.CID, issued_utc="2026-12-12T00:00:00Z",
                     expires_utc="2026-12-13T00:00:00Z")
    for k, v in TA.env(a, cid=F.CID).items():
        mp.setenv(k, v)
    return F, sim


def _doc(F, rows, now):
    d = TR.risk_doc(utc_day=now.strftime("%Y-%m-%d"))
    d["as_of_utc"] = (now - dt.timedelta(seconds=1)).isoformat()
    d["account_risk"]["venue_basis"]["summary"]["as_of"] = (
        now - dt.timedelta(seconds=600)).isoformat()
    d["account_risk"][SNAP.BLOCK_KEY] = snap(rows, now)["account_risk"][
        SNAP.BLOCK_KEY]
    return d


def _publisher_rows(F, ex, now, extra=()):
    """What 4ffc5306 publishes: the pinned 0150z row, plus a
    RECENT_UNBOOKED_WORST_CASE row for each market where our venue fills
    exist (immediately, mid-window), at the fills' worst case."""
    rows = [dict(ROW_0150)]
    for m in ex.pending_settlement():
        inv = ex.inventory(m)
        cost = D(str(inv[C.UP]["cost"])) + D(str(inv[C.DOWN]["cost"]))
        worst = min(D(str(inv[C.UP]["qty"])), D(str(inv[C.DOWN]["qty"]))) \
            - cost
        if worst < 0:
            rows.append({"market": m, "usd": str(worst),
                         "reason": "RECENT_UNBOOKED_WORST_CASE",
                         "up_qty": str(inv[C.UP]["qty"]),
                         "dn_qty": str(inv[C.DOWN]["qty"]),
                         "cost": str(cost), "fees": "0.0000"})
    rows.extend(extra)
    return rows


def _drive(F, sim, extra=()):
    seen = []

    def risk_fn(now, own):
        rows = _publisher_rows(F, sim.ex, now, extra)
        doc = _doc(F, rows, now)
        r = R.account_risk(
            url="http://15m/registry", now=now, own_unaccounted=own,
            fetch=lambda u: doc,
            own_pending=lambda: R.own_pending_reserve_context(sim.ex, now))
        strict = R.account_risk(url="http://15m/registry", now=now,
                                own_unaccounted=own, fetch=lambda u: doc)
        seen.append((now, rows, r, strict))
        return r

    sim.session.risk_fn = risk_fn
    rep = sim.session.run()
    return rep, seen


@pytest.mark.parametrize("params", [
    json.dumps({"phased": 2}),
    json.dumps({"phased": 2, "two_sided_open": True})])
def test_combined_mid_window_unbooked_own_reserve_does_not_block(
        tmp_path, monkeypatch, params):
    F, sim = _sim(tmp_path, monkeypatch, params)
    rep, seen = _drive(F, sim)
    mid = [(t, rows, r, st) for t, rows, r, st in seen
           if len(rows) == 2 and (t - F.T0).total_seconds() < 300]
    assert mid, "no mid-window own reserve observed"
    for t, rows, r, st in mid:
        assert st["ok"] is False and "ITEM_COUNT_MISMATCH" in st["reason"]
        assert r["ok"] is True, (t, r.get("reason"))
        ra = r["reserve_allowlist"]
        # the worst case stays reserved: own row's full usd in the totals
        assert D(ra["own_pending_usd"]) == D(rows[1]["usd"])
        assert D(ra["total_usd"]) == D("-0.16")
    assert not [r for *_x, r, _s in seen
                if "ITEM_COUNT_MISMATCH" in str(r.get("reason"))]
    # orders kept flowing after the own reserve first appeared
    first = mid[0][0].timestamp()
    sent_after = [s for s in sim.venue.sent
                  if float(s.get("t", first + 1)) >= first]
    assert sent_after
    assert len(sim.venue.sent) > 1


@pytest.mark.parametrize("params", [
    json.dumps({"phased": 2}),
    json.dumps({"phased": 2, "two_sided_open": True})])
def test_combined_window_end_pending_next_window_and_restart(
        tmp_path, monkeypatch, params):
    """M0 ends with its own settlement still pending (venue settles late).
    The next window's pre-trade reserve check passes; a restart (fresh
    executor on the same durable ledger, reset process state) keeps the
    ORIGINAL timeout (M0 close + 600 s) and blocks after it; negatives
    still block."""
    import test_l5_btc5m_winwin_live_fix2 as F0
    F, sim = _sim(tmp_path, monkeypatch, params, settle_after=10_000.0,
                  path=F0.one_way)
    rep, seen = _drive(F, sim)
    assert F.M0 in sim.ex.pending_settlement()
    close = F.T0 + dt.timedelta(seconds=300)
    nxt = close + dt.timedelta(seconds=20)      # the next window, trading
    rows = _publisher_rows(F, sim.ex, nxt)
    assert len(rows) == 2
    for k, v in TA._tr_env().items():
        if k not in (RA.ALLOWLIST_ENV, RA.SHA256_ENV, RA.CAMPAIGN_ENV):
            monkeypatch.setenv(k, v)

    def verdict(ex, now, extra=()):
        # the exact reserve step account_risk runs (the campaign-ledger
        # reconciliation that precedes it needs the session's own figures)
        doc = _doc(F, _publisher_rows(F, ex, now, extra), now)
        v = R.reserve_allowlist_verdict(
            doc, now=now, own_pending=R.own_pending_reserve_context(ex, now))
        return dict(v, reserve_allowlist=v)

    _v = verdict(sim.ex, nxt)
    assert _v["ok"] is True, (_v.get("reason"), _v.get("reserve_allowlist"))
    # simulated restart mid-pending
    importlib.reload(RA)
    R._RESERVE_CLS_LAST["sig"] = None
    ex2 = X.Btc5mExecutor(sim.venue, sim.ledger, now_fn=lambda: nxt)
    assert ex2.pending_settlement() == sim.ex.pending_settlement()
    assert verdict(ex2, close + dt.timedelta(seconds=599))["ok"] is True
    late = verdict(ex2, close + dt.timedelta(seconds=601))
    assert late["ok"] is False
    assert late["reason"] == "RESERVE_ALLOWLIST:ITEM_COUNT_MISMATCH"
    assert any(c.get("why") == "PAST_GRACE"
               for c in late["reserve_allowlist"]["classification"])
    # negatives: an unknown extra item, and a mismatched own amount
    unk = {"market": "cpc-btc-updown-5m-2026-12-12-1815z", "usd": "-0.05",
           "reason": "RECENT_UNBOOKED_WORST_CASE"}
    assert verdict(ex2, nxt, extra=[unk])["ok"] is False
    w = D(R.own_pending_reserve_context(ex2, nxt)[F.M0]["worst_case_usd"])
    doc = _doc(F, [dict(ROW_0150),
                   {"market": F.M0, "usd": str(-(w + D("0.02"))),
                    "reason": "RECENT_UNBOOKED_WORST_CASE"}], nxt)
    bad = R.reserve_allowlist_verdict(
        doc, now=nxt, own_pending=R.own_pending_reserve_context(ex2, nxt))
    assert bad["ok"] is False


@pytest.mark.parametrize("params", [
    json.dumps({"phased": 2}),
    json.dumps({"phased": 2, "two_sided_open": True})])
def test_combined_next_window_session_places_orders_with_m0_unbooked(
        tmp_path, monkeypatch, params):
    """1820z settles in the lane 20 s after its close (live 1940z: 24 s);
    the publisher keeps its RECENT_UNBOOKED_WORST_CASE row until it books
    it (here 3 minutes later). The production Session for the NEXT window
    (1825z), on the same executor and durable ledger, passes the reserve
    check and its orders reach the venue; the strict reading blocks."""
    import test_l5_btc5m_winwin_live_fix2 as F0
    from src import l5_btc5m_runner as RUN
    F, sim = _sim(tmp_path, monkeypatch, params, settle_after=320.0,
                  path=F0.one_way)
    T1 = F.T0 + dt.timedelta(minutes=5)
    M1 = "cpc-btc-updown-5m-2026-12-12-1825z"
    booked_at = T1 + dt.timedelta(minutes=3)
    snap_m0 = {}

    def rows_at(now):
        rows = _publisher_rows(F, sim.ex, now)
        have = {r["market"] for r in rows}
        if F.M0 in have:
            snap_m0["row"] = [r for r in rows if r["market"] == F.M0][0]
        elif "row" in snap_m0 and now < booked_at:
            rows.append(dict(snap_m0["row"]))      # publisher not booked yet
        return rows

    seen = []

    def risk_fn(now, own):
        doc = _doc(F, rows_at(now), now)
        by = getattr(own, "by_market", None) or {}
        if F.M0 in by:
            # the account service has retired M0's result (so the lane's
            # own CAMPAIGN_LEDGER reconciliation passes) while the account
            # JOURNAL still holds the unbooked worst-case row: only the
            # reserve row lags. Modelled; see the report.
            doc["account_risk"]["retired_results_utc_day"] = {
                "utc_day": now.strftime("%Y-%m-%d"),
                "results": {F.M0: str(by[F.M0])}}
        r = R.account_risk(
            url="http://15m/registry", now=now, own_unaccounted=own,
            fetch=lambda u: doc,
            own_pending=lambda: R.own_pending_reserve_context(sim.ex, now))
        strict = R.reserve_allowlist_verdict(doc, now=now)
        seen.append((now, doc, r, strict))
        return r

    sim.session.risk_fn = risk_fn
    sim.session.run()
    assert F.M0 not in sim.ex.pending_settlement()      # lane settled it
    monkeypatch.setenv(X.MARKET_ENV, M1)
    monkeypatch.setenv("RAILWAY_DEPLOYMENT_ID", "offline-test-deployment")
    n0 = len(sim.venue.sent)
    assert sim.clock() < booked_at.timestamp()
    sess = RUN.Session(
        market=M1, executor=sim.ex, transport=sim.venue,
        root=str(tmp_path / "root"), book_fn=sim._book,
        p_fn=lambda m, ws, now: {"ok": True, "p_up": "0.63"},
        risk_fn=risk_fn, halt_fn=TR.ok_halt, clock=sim.clock,
        sleep=sim.clock.sleep, arm_fn=None, max_windows=24,
        bounds_fn=lambda m: {
            "start": T1.isoformat(),
            "end": (T1 + dt.timedelta(minutes=5)).isoformat(),
            "source": "VENUE"} if m == M1 else None)
    k0 = len(seen)
    sess.run()
    in_m1 = [x for x in seen[k0:] if x[0] < booked_at]
    assert in_m1, "no next-window risk checks before the publisher booked"
    for now, doc, r, strict in in_m1:
        largest = SNAP.find(doc)["reserve"]["largest"]
        assert F.M0 in {x["market"] for x in largest}
        assert strict["ok"] is False
        assert "RESERVE_ALLOWLIST" not in str(r.get("reason")), r
    sent_m1 = sim.venue.sent[n0:]
    assert sent_m1, [e for e in sess.events
                     if e["kind"] == "L5_BTC5M_BLOCKED"][:3]


# ------------------------------------------------- arming package + readiness

def test_arming_package_two_sided_flag_and_side_cap(tmp_path, monkeypatch):
    import test_l5_btc5m_winwin_live_fix2 as F
    from src import l5_btc5m_readiness as READY
    PKG = F.PKG
    off = PKG.winwin_phased_vars(True, mode=2)
    assert json.loads(off["L5_BTC5M_WINWIN_SEED_PARAMS"]) == {"phased": 2}
    on = PKG.winwin_phased_vars(True, mode=2, two_sided_open=True)
    assert json.loads(on["L5_BTC5M_WINWIN_SEED_PARAMS"]) == {
        "phased": 2, "two_sided_open": True}
    with pytest.raises(SystemExit):
        PKG.winwin_phased_vars(True, mode=1, two_sided_open=True)
    with pytest.raises(SystemExit, match="needs --winwin-phased 2"):
        PKG.main(["--t0", "2026-12-13T00:00:00Z", "--campaign-id", "x",
                  "--issued", "2026-12-12T23:00:00Z", "--two-sided-open"])

    pkg, _ = F.package()
    also = {"L5_BTC5M_CAMPAIGN": "ON", "L5_BTC5M_ACCUMULATION": "ALL", **on}
    arm = PKG.arm_set(pkg, also)
    assert arm["L5_BTC5M_STRADDLE_MAX_SIDE_USD"] == "1.20"
    assert json.loads(arm["L5_BTC5M_WINWIN_SEED_PARAMS"])["two_sided_open"]
    monkeypatch.setattr(F, "package", lambda: (pkg, arm))
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating)
    r = READY.evaluate(market=F.M0, now=F.T0 + dt.timedelta(seconds=1))
    assert r["blockers"] == [], r["blockers"]
    del sim
