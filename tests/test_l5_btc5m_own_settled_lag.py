"""Own SETTLED window, not yet booked by the publisher (default OFF flag
L5_ALLOWLIST_OWN_SETTLED_LAG_TOLERANT).

Live 2026-12-14, campaign btc5m-size-20261214-1900z, 19:20:05Z (window
1920z): the reserve snapshot held the pinned historical 0150z item plus the
lane's OWN venue-resolved windows 1905z (-0.08) and 1910z (-0.0375), both
RECENT_UNBOOKED_VENUE_RESOLVED. 1910z was classified own pending; 1905z,
closed 605 s earlier, fell past OWN_PENDING_GRACE_S (anchored at the window
close) and out of the runner's own-pending list, so it was UNEXPLAINED /
NOT_OWN_PENDING_CAMPAIGN_MARKET and the window sat out on
ITEM_COUNT_MISMATCH. The lane had settled 1905z at ~19:10:46Z and its own
campaign reconciliation (anchored at that settlement) still listed it
within grace until 19:20:46Z.

Flag off: byte-for-byte the strict behaviour. Flag on: the row is left out
of the allowlist COUNT (never out of any total or headroom) only when the
lane itself settled it from the venue within the grace of its settlement
and the row is no larger than the lane's own settled loss."""
import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_account_snapshot as SNAP
from src import l5_arm_reserve_allowlist as RA
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R

import test_l5_arm_reserve_allowlist as TA
import test_l5_btc5m_pending_settlement_reserve as PS
import test_l5_btc5m_runner as TR

UTC = dt.timezone.utc
FLAG = RA.OWN_SETTLED_LAG_ENV
RV = "RECENT_UNBOOKED_VENUE_RESOLVED"
SU = "SETTLEMENT_UNKNOWN_WORST_CASE"
LIVE_NOW = dt.datetime(2026, 12, 14, 19, 20, 5, tzinfo=UTC)
M1905 = "cpc-btc-updown-5m-2026-12-14-1905z"
M1910 = "cpc-btc-updown-5m-2026-12-14-1910z"
M1915 = "cpc-btc-updown-5m-2026-12-14-1915z"
HIST = {"market": TA.MKT, "usd": "-0.16000000", "reason": SU}
SETTLED_AT = {M1905: dt.datetime(2026, 12, 14, 19, 10, 46, tzinfo=UTC),
              M1910: dt.datetime(2026, 12, 14, 19, 15, 40, tzinfo=UTC)}
LOSS = {M1905: D("0.08"), M1910: D("0.0375")}
LIVE_ROWS = [dict(HIST),
             {"market": M1905, "usd": "-0.08000000", "reason": RV},
             {"market": M1910, "usd": "-0.03750000", "reason": RV}]


def env(on, a=None):
    a = a or TA.allowlist(issued_utc="2026-12-14T00:00:00Z",
                          expires_utc="2026-12-15T00:00:00Z")
    e = TA.env(a)
    if on:
        e[FLAG] = "1"
    return e


def check(rows, own_pending, *, on, now=LIVE_NOW):
    e = env(on)
    return RA.check(SNAP.find(PS.snap(rows, now)), now=now,
                    campaign_id=e[RA.CAMPAIGN_ENV], env=e,
                    own_pending=own_pending)


# ------------------------------------------------------- the lane's ledger

class SettledEx:
    """The durable ledger after the lane settled its own windows."""

    def __init__(self, settled=(M1905, M1910), pnl=None, provisional=False,
                 at=None, open_in=None, fills_in=None):
        pnl, at = dict(pnl or {}), dict(at or {})
        self._ledger = {"orders": {}, "settled": {}}
        self.cost = {}
        for i, m in enumerate(fills_in if fills_in is not None
                              else (M1905, M1910)):
            self._ledger["orders"]["f%d" % i] = {
                "market": m, "state": X.FILLED, "qty": "0.20",
                "filled_qty": "0.20", "price": "0.40"}
            self.cost[m] = LOSS.get(m, D("0.08"))
        for m in settled:
            self._ledger["settled"][m] = {
                "market": m, "up_won": False, "provisional": provisional,
                "unresolved_orders": [],
                "settlement_pnl": str(pnl.get(m, -LOSS.get(m, D("0.08")))),
                "settled_at": at.get(m, SETTLED_AT.get(
                    m, LIVE_NOW - dt.timedelta(seconds=60))).isoformat()}
        if open_in:
            self._ledger["orders"]["o"] = {
                "market": open_in, "state": X.LIVE, "qty": "1",
                "filled_qty": "0", "price": "0.10"}

    def pending_settlement(self):
        return []

    def inventory(self, m):
        return {C.UP: {"qty": D("0.20"), "cost": self.cost.get(m, D(0))},
                C.DOWN: {"qty": D("0"), "cost": D("0")}}

    def fees_paid(self, m):
        return {C.UP: D("0")}


def ctx(mp, ex, *, on, now=LIVE_NOW, covers=lambda m, n: True, foreign=""):
    from src import l5_behaviour_probe as PROBE
    mp.setenv(PROBE.CAMPAIGN_DOC_ENV, "{}")
    mp.setenv(R.NOT_THIS_LANE_ENV, foreign)
    if on:
        mp.setenv(FLAG, "1")
    else:
        mp.delenv(FLAG, raising=False)
    return R.own_pending_reserve_context(ex, now, covers=covers)


@pytest.fixture(autouse=True)
def _fresh_log_state():
    R._RESERVE_CLS_LAST["sig"] = None
    yield
    R._RESERVE_CLS_LAST["sig"] = None


def _cls(out):
    return {c["market"]: c for c in out.get("classification") or []}


# ------------------------------------------------- the 1920z case, end to end

def test_live_1920z_flag_off_reproduces_the_block(monkeypatch):
    op = ctx(monkeypatch, SettledEx(), on=False)
    # the strict context: 1910z still inside window+grace, 1905z is not
    assert sorted(op) == [M1910]
    assert "own_settled" not in op[M1910] and "listed_by" not in op[M1910]
    out = check(LIVE_ROWS, op, on=False)
    assert out["ok"] is False
    assert out["reason"] == "RESERVE_ALLOWLIST:ITEM_COUNT_MISMATCH"
    c = _cls(out)
    assert c[M1905]["class"] == "UNEXPLAINED"
    assert c[M1905]["why"] == "NOT_OWN_PENDING_CAMPAIGN_MARKET"
    assert c[M1910]["class"] == "OWN_PENDING_SETTLEMENT"


def test_live_1920z_flag_on_passes_and_still_totals(monkeypatch):
    op = ctx(monkeypatch, SettledEx(), on=True)
    assert sorted(op) == [M1905, M1910]
    assert op[M1905]["listed_by"] == RA.OWN_SETTLED_LISTED_BY
    assert "listed_by" not in op[M1910]
    assert op[M1905]["own_settled"]["settlement_pnl"] == "-0.08"
    out = check(LIVE_ROWS, op, on=True)
    assert out["ok"] is True, out
    c = _cls(out)
    assert c[M1905]["class"] == "OWN_PENDING_SETTLEMENT"
    assert c[M1905]["basis"] == "OWN_SETTLED_NOT_YET_BOOKED"
    assert c[M1910]["class"] == "OWN_PENDING_SETTLEMENT"
    # both own losses stay in the reserve total the check compares
    assert D(out["own_pending_usd"]) == D("-0.1175")
    assert out["own_pending_markets"] == [M1905, M1910]


def test_flag_on_still_requires_the_exact_reserve_total(monkeypatch):
    op = ctx(monkeypatch, SettledEx(), on=True)
    d = PS.snap(LIVE_ROWS)
    s = dict(SNAP.find(d))
    s["reserve"] = dict(s["reserve"], unresolved_usd="-0.16")
    s = SNAP.seal({k: v for k, v in s.items() if k != SNAP.HASH_KEY})
    e = env(True)
    out = RA.check(s, now=LIVE_NOW, campaign_id=e[RA.CAMPAIGN_ENV], env=e,
                   own_pending=op)
    assert out["reason"] == "RESERVE_ALLOWLIST:RESERVE_TOTAL_MISMATCH"


# ------------------------------------------------- still fail closed (flag on)

def _blocked(out):
    assert out["ok"] is False
    assert out["reason"] == "RESERVE_ALLOWLIST:ITEM_COUNT_MISMATCH", out


def test_foreign_market_still_blocked(monkeypatch):
    op = ctx(monkeypatch, SettledEx(), on=True, foreign=M1905)
    assert M1905 not in op
    _blocked(check(LIVE_ROWS, op, on=True))


def test_non_campaign_market_still_blocked(monkeypatch):
    op = ctx(monkeypatch, SettledEx(), on=True,
             covers=lambda m, n: m != M1905)
    assert M1905 not in op
    _blocked(check(LIVE_ROWS, op, on=True))


def test_past_grace_of_the_lanes_settlement_still_blocked(monkeypatch):
    # 19:20:47Z: 601 s after the lane settled 1905z (the reconciliation
    # fails it at the same moment)
    late = SETTLED_AT[M1905] + dt.timedelta(seconds=601)
    op = ctx(monkeypatch, SettledEx(), on=True, now=late)
    assert M1905 not in op
    _blocked(check(LIVE_ROWS, op, on=True, now=late))
    # even if a context still named it, the allowlist re-checks the age
    stale = {M1905: {"worst_case_usd": "0.08", "own_settled": {
        "venue_resolved": True, "provisional": False,
        "settled_at": SETTLED_AT[M1905].isoformat(),
        "settlement_pnl": "-0.08"}},
        M1910: {"worst_case_usd": "0.0375"}}
    out = check(LIVE_ROWS, stale, on=True, now=late)
    _blocked(out)
    assert _cls(out)[M1905]["why"] == "PAST_GRACE"


def test_usd_larger_than_own_settled_loss_still_blocked(monkeypatch):
    # worst case 0.08 (passes the worst-case test) but the lane settled
    # only a 0.05 loss: 0.08 > 0.05 + 0.01
    op = ctx(monkeypatch, SettledEx(pnl={M1905: D("-0.05")}), on=True)
    out = check(LIVE_ROWS, op, on=True)
    _blocked(out)
    assert _cls(out)[M1905]["why"] == "PAST_GRACE"
    # and above the worst case as well
    rows = [dict(HIST), {"market": M1905, "usd": "-0.20", "reason": RV},
            LIVE_ROWS[2]]
    op = ctx(monkeypatch, SettledEx(), on=True)
    out = check(rows, op, on=True)
    _blocked(out)
    assert _cls(out)[M1905]["why"] == "RESERVE_EXCEEDS_OWN_WORST_CASE"


def test_settled_win_never_explains_a_negative_row(monkeypatch):
    op = ctx(monkeypatch, SettledEx(pnl={M1905: D("0.12")}), on=True)
    out = check(LIVE_ROWS, op, on=True)
    _blocked(out)
    assert _cls(out)[M1905]["why"] == "PAST_GRACE"


def test_market_not_settled_in_the_ledger_still_blocked(monkeypatch):
    op = ctx(monkeypatch, SettledEx(settled=(M1910,)), on=True)
    assert M1905 not in op
    _blocked(check(LIVE_ROWS, op, on=True))


def test_provisional_settlement_still_blocked(monkeypatch):
    op = ctx(monkeypatch, SettledEx(provisional=True), on=True)
    assert M1905 not in op
    _blocked(check(LIVE_ROWS, op, on=True))


def test_settlement_before_window_close_still_blocked(monkeypatch):
    early = {M1905: dt.datetime(2026, 12, 14, 19, 9, 59, tzinfo=UTC)}
    op = ctx(monkeypatch, SettledEx(at=early), on=True)
    assert M1905 not in op
    _blocked(check(LIVE_ROWS, op, on=True))


def test_no_own_fills_still_blocked(monkeypatch):
    op = ctx(monkeypatch, SettledEx(fills_in=(M1910,)), on=True)
    assert M1905 not in op
    _blocked(check(LIVE_ROWS, op, on=True))


def test_reason_not_pending_settlement_still_blocked(monkeypatch):
    rows = [dict(HIST),
            {"market": M1905, "usd": "-0.08", "reason": "MANUAL_HOLD"},
            LIVE_ROWS[2]]
    op = ctx(monkeypatch, SettledEx(), on=True)
    out = check(rows, op, on=True)
    _blocked(out)
    assert _cls(out)[M1905]["why"] == "REASON_NOT_PENDING_SETTLEMENT"


def test_open_order_in_a_settled_market_gets_no_settled_basis(monkeypatch):
    op = ctx(monkeypatch, SettledEx(open_in=M1905), on=True)
    # listed by the existing open-order rule, but without `own_settled`
    assert "own_settled" not in op[M1905] and "listed_by" not in op[M1905]
    _blocked(check(LIVE_ROWS, op, on=True))


def test_allowlist_flag_off_ignores_a_settled_context():
    """The runner's on-context fed to an allowlist with the flag off: the
    1905z row stays PAST_GRACE exactly as before."""
    op = {M1905: {"worst_case_usd": "0.08", "own_settled": {
        "venue_resolved": True, "provisional": False,
        "settled_at": SETTLED_AT[M1905].isoformat(),
        "settlement_pnl": "-0.08"}, "listed_by": RA.OWN_SETTLED_LISTED_BY},
        M1910: {"worst_case_usd": "0.0375"}}
    out = check(LIVE_ROWS, op, on=False)
    _blocked(out)
    assert _cls(out)[M1905]["why"] == "PAST_GRACE"
    assert check(LIVE_ROWS, op, on=True)["ok"] is True


def test_settled_only_entry_never_explains_a_positions_lag(tmp_path):
    rec = {"status": "RESERVED", "reasons": [],
           "alerts": ["POSITIONS_LAGGING:1"],
           "positions": {"evaluated": True, "mismatch_count": 1,
                         "mismatches": [{"market": M1905,
                                         "journal_net": "0",
                                         "venue_net": "0.2"}]}}
    info = {"worst_case_usd": "0.08", "listed_by": RA.OWN_SETTLED_LISTED_BY,
            "coverage": {"basis": RA.POSITIONS_LAGGING_COVERAGE_BASIS,
                         "filled_qty": "0.2", "open_left_qty": "0",
                         "open_left_usd": "0", "open_orders": 0,
                         "uncertain_orders": 0,
                         "cancel_requested_orders": 0}}
    e = {RA.POSITIONS_LAGGING_ENV: "1",
         RA.POSITIONS_LAGGING_STATE_ENV: str(tmp_path / "lag.json"), FLAG: "1"}
    got = RA._positions_lagging_transient(rec["alerts"], rec, {M1905: info},
                                          LIVE_NOW, e, "cid")
    assert got == {"ok": False, "why": "NOT_OWN_RECENT_MARKET",
                   "market": M1905}


# ------------------------------------------- flags off: context unchanged

def test_context_flag_off_is_the_strict_context(monkeypatch):
    for now in (LIVE_NOW, LIVE_NOW - dt.timedelta(seconds=300)):
        off = ctx(monkeypatch, SettledEx(), on=False, now=now)
        for v in off.values():
            assert set(v) == {"worst_case_usd", "coverage"}
        on = ctx(monkeypatch, SettledEx(), on=True, now=now)
        for m, v in off.items():
            assert {k: on[m][k] for k in v} == v


# ------------------------------------------- account_risk: numbers identical

TR_1445 = "cpc-btc-updown-5m-2026-11-12-1445z"   # closed 630 s before TR.NOW
TR_SETTLED = dt.datetime(2026, 11, 12, 14, 50, 45, tzinfo=UTC)   # 585 s


def _risk(mp, rows, own_pending, on):
    for k, v in TA._tr_env().items():
        mp.setenv(k, v)
    if on:
        mp.setenv(FLAG, "1")
    else:
        mp.delenv(FLAG, raising=False)
    d = TR.risk_doc()
    d["account_risk"][SNAP.BLOCK_KEY] = PS.snap(rows, TR.NOW)[
        "account_risk"][SNAP.BLOCK_KEY]
    return R.account_risk(url="http://15m/registry", now=TR.NOW,
                          own_unaccounted=D("-0.08"), fetch=lambda u: d,
                          own_pending=own_pending)


def _tr_ctx(mp, on):
    """The lane's context, built with a campaign document set (as live),
    then handed to account_risk as the runner does. The campaign document
    is removed again so account_risk's own campaign reconciliation (which
    needs the full own-results breakdown) is not part of this test."""
    from src import l5_behaviour_probe as PROBE
    mp.setenv(PROBE.CAMPAIGN_DOC_ENV, "{}")
    mp.setenv(R.NOT_THIS_LANE_ENV, "")
    if on:
        mp.setenv(FLAG, "1")
    else:
        mp.delenv(FLAG, raising=False)
    ex = SettledEx(settled=(TR_1445,), fills_in=(TR_1445,),
                   at={TR_1445: TR_SETTLED}, pnl={TR_1445: D("-0.08")})
    got = R.own_pending_reserve_context(ex, TR.NOW,
                                        covers=lambda m, n: True)
    mp.delenv(PROBE.CAMPAIGN_DOC_ENV, raising=False)
    assert (TR_1445 in got) is on
    return lambda: got


def test_account_risk_flag_on_passes_with_every_number_unchanged(
        monkeypatch):
    rows = [dict(TA.ROW_OLD), {"market": TR_1445, "usd": "-0.08",
                               "reason": RV}]
    off = _risk(monkeypatch, rows, _tr_ctx(monkeypatch, False), False)
    assert off["ok"] is False
    assert off["reason"] == ("ACCOUNT_SNAPSHOT:RESERVE_ALLOWLIST:"
                             "ITEM_COUNT_MISMATCH")
    on = _risk(monkeypatch, rows, _tr_ctx(monkeypatch, True), True)
    assert on["ok"] is True, on
    nums = [k for k in on if k.endswith("_usd") or k.endswith("_room_usd")]
    assert "loss_room_usd" in nums
    for k in nums:
        assert on[k] == off[k], k
    # the lane's own unbooked loss is still added in full
    assert on["btc5m_losses_not_yet_in_account_ledger_usd"] == \
        off["btc5m_losses_not_yet_in_account_ledger_usd"]


# ------------------------------------------- the boot-time pre-arm gate

def _gate(mp, rows, on, with_ctx=True):
    e = env(on)
    doc = TA.snapshot(rows=rows, reserve=str(sum(D(r["usd"]) for r in rows)),
                      by_reason=SNAP_BR(rows), now=LIVE_NOW)
    kw = {}
    if with_ctx:
        ex = SettledEx()
        kw["own_pending"] = lambda: ctx(mp, ex, on=on)
    return R.prearm_headroom_gate(url="http://x", now=LIVE_NOW,
                                  fetch=lambda u: doc, env=e, **kw)


def SNAP_BR(rows):
    br = {}
    for r in rows:
        b = br.setdefault(r["reason"].split(":")[0], {"n": 0, "usd": D(0)})
        b["n"] += 1
        b["usd"] += D(r["usd"])
    return {k: {"n": v["n"], "usd": str(v["usd"])} for k, v in br.items()}


def test_prearm_without_context_is_strict_as_before(monkeypatch):
    out = _gate(monkeypatch, LIVE_ROWS, on=False, with_ctx=False)
    assert out["verdict"] == "REFUSE"
    assert out["reason"] == ("ACCOUNT_SNAPSHOT:RESERVE_ALLOWLIST:"
                             "ITEM_COUNT_MISMATCH")


def test_prearm_flag_on_with_context_arms_and_headroom_is_unchanged(
        monkeypatch):
    off = _gate(monkeypatch, LIVE_ROWS, on=False, with_ctx=False)
    on = _gate(monkeypatch, LIVE_ROWS, on=True)
    assert on["verdict"] == "ARM_OK", on
    for k in ("headroom_usd", "lifetime_headroom_usd",
              "conservative_lifetime_usd", "unresolved_reserve_usd"):
        assert on[k] == off[k], k
    assert D(on["unresolved_reserve_usd"]) == D("-0.2775")


def test_prearm_flag_on_foreign_row_still_refuses(monkeypatch):
    rows = LIVE_ROWS + [{"market": M1915, "usd": "-0.05", "reason": RV}]
    out = _gate(monkeypatch, rows, on=True)
    assert out["verdict"] == "REFUSE"
    assert out["reason"] == ("ACCOUNT_SNAPSHOT:RESERVE_ALLOWLIST:"
                             "ITEM_COUNT_MISMATCH")


def test_main_passes_context_to_prearm_only_under_the_flag():
    import inspect
    src = inspect.getsource(R.main)
    i = src.index("prearm_headroom_gate(")
    seg = src[i - 600:i + 500]
    assert "RALLOW.own_settled_lag_on()" in seg
    assert "own_pending_reserve_context(ex, _pnow)" in seg
