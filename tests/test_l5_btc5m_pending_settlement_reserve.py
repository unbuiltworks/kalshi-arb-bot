"""Own pending campaign settlement vs the owner-pinned reserve allowlist.

Live 2026-12-12 19:44:01Z-19:45:24Z: the publisher reserved the campaign's
own just-closing window (1940z) at its worst case beside the one pinned
historical item, so the snapshot had 2 reserve items against 1 allowlisted
and every new order was refused ITEM_COUNT_MISMATCH until the venue settled.

A row that is PROVABLY this lane's own pending campaign settlement is now
left out of the allowlist COUNT (never out of any total or headroom); every
ambiguous row still fails closed exactly as before."""
import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_arm_reserve_allowlist as RA
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R

import test_l5_arm_reserve_allowlist as TA
import test_l5_btc5m_runner as TR

UTC = dt.timezone.utc
LIVE_NOW = dt.datetime(2026, 12, 12, 19, 44, 1, tzinfo=UTC)
OWN = "cpc-btc-updown-5m-2026-12-12-1940z"
SU = "SETTLEMENT_UNKNOWN_WORST_CASE"
HIST = {"market": TA.MKT, "usd": "-0.16", "reason": SU}


def own_row(m=OWN, usd="-0.30", reason=SU):
    return {"market": m, "usd": usd, "reason": reason}


def snap(rows, now=LIVE_NOW):
    tot = sum((D(r["usd"]) for r in rows), D(0))
    br = {}
    for r in rows:
        k = r["reason"].split(":")[0]
        b = br.setdefault(k, {"n": 0, "usd": D(0)})
        b["n"] += 1
        b["usd"] += D(r["usd"])
    br = {k: {"n": v["n"], "usd": str(v["usd"])} for k, v in br.items()}
    return TA.snapshot(rows=rows, reserve=str(tot), by_reason=br, now=now)


def check(rows, own_pending, *, now=LIVE_NOW, e=None):
    from src import l5_account_snapshot as SNAP
    e = e or TA.env()
    return RA.check(SNAP.find(snap(rows, now)), now=now,
                    campaign_id=e[RA.CAMPAIGN_ENV], env=e,
                    own_pending=own_pending)


LANE = {OWN: {"worst_case_usd": "0.30"}}


@pytest.fixture(autouse=True)
def _fresh_log_state():
    R._RESERVE_CLS_LAST["sig"] = None
    yield
    R._RESERVE_CLS_LAST["sig"] = None


# ------------------------------------------------------- the live sequence

def test_live_sequence_strict_reproduces_the_block():
    out = check([HIST, own_row()], None)
    assert out["ok"] is False
    assert out["reason"] == "RESERVE_ALLOWLIST:ITEM_COUNT_MISMATCH"
    assert out["snapshot_items"] == 2 and out["allowlist_items"] == 1


def test_live_sequence_own_pending_is_allowed_and_still_totalled():
    out = check([HIST, own_row()], LANE)
    assert out["ok"] is True, out
    assert out["own_pending_markets"] == [OWN]
    assert out["own_pending_usd"] == "-0.30"
    assert out["total_usd"] == "-0.16"          # allowlist not widened
    cls = {c["market"]: c["class"] for c in out["classification"]}
    assert cls == {TA.MKT: "ALLOWLISTED_HISTORICAL",
                   OWN: "OWN_PENDING_SETTLEMENT"}


def test_before_window_end_within_window_is_own_pending():
    # 19:44:01 is inside the 1940z window; after the close it is too
    for now in (LIVE_NOW, dt.datetime(2026, 12, 12, 19, 45, 24, tzinfo=UTC)):
        assert check([HIST, own_row()], LANE, now=now)["ok"] is True


# --------------------------------------------------------------- negatives

def _blocked(out, reason="RESERVE_ALLOWLIST:ITEM_COUNT_MISMATCH"):
    assert out["ok"] is False, out
    assert out["reason"] == reason


def test_unknown_second_item_blocked():
    other = own_row(m="cpc-btc-updown-5m-2026-12-12-1930z")
    out = check([HIST, other], LANE)
    _blocked(out)
    assert out["classification"][1]["why"] == \
        "NOT_OWN_PENDING_CAMPAIGN_MARKET"


def test_no_lane_context_blocked():
    _blocked(check([HIST, own_row()], {}))


def test_past_grace_blocked():
    late = dt.datetime(2026, 12, 12, 19, 45, tzinfo=UTC) + dt.timedelta(
        seconds=RA.OWN_PENDING_GRACE_S + 1)
    out = check([HIST, own_row()], LANE, now=late)
    _blocked(out)
    assert out["classification"][1]["why"] == "PAST_GRACE"


def test_window_not_yet_open_blocked():
    fut = own_row(m="cpc-btc-updown-5m-2026-12-12-1950z")
    _blocked(check([HIST, fut], {fut["market"]: {"worst_case_usd": "1"}}))


def test_reserve_worse_than_own_worst_case_blocked():
    out = check([HIST, own_row(usd="-0.40")], LANE)
    _blocked(out)
    assert out["classification"][1]["why"] == \
        "RESERVE_EXCEEDS_OWN_WORST_CASE"


def test_reason_not_pending_settlement_blocked():
    _blocked(check([HIST, own_row(reason="AUDITED_RESERVE:x")], LANE))


def test_unreadable_worst_case_blocked():
    _blocked(check([HIST, own_row()], {OWN: {"worst_case_usd": None}}))


def test_two_extras_one_own_blocked():
    other = own_row(m="cpc-btc-updown-5m-2026-12-12-1935z", usd="-0.01")
    _blocked(check([HIST, own_row(), other], LANE))


def test_allowlist_hash_mismatch_blocked():
    _blocked(check([HIST, own_row()], LANE, e=TA.env(pin="0" * 64)),
             "RESERVE_ALLOWLIST:PIN_MISMATCH")


def test_campaign_mismatch_blocked():
    _blocked(check([HIST, own_row()], LANE, e=TA.env(cid="another")),
             "RESERVE_ALLOWLIST:WRONG_CAMPAIGN")


def test_total_mismatch_still_blocked():
    from src import l5_account_snapshot as SNAP
    d = snap([HIST, own_row()])
    s = dict(SNAP.find(d))
    s["reserve"] = dict(s["reserve"], unresolved_usd="-0.16")
    s = SNAP.seal({k: v for k, v in s.items() if k != SNAP.HASH_KEY})
    out = RA.check(s, now=LIVE_NOW, campaign_id=TA.CID, env=TA.env(),
                   own_pending=LANE)
    _blocked(out, "RESERVE_ALLOWLIST:RESERVE_TOTAL_MISMATCH")


# ------------------------------------------- the lane's context (ownership)

class FakeEx:
    def __init__(self, pend=(OWN,), raise_=False, open_px=None):
        self.pend, self.raise_ = list(pend), raise_
        self._ledger = {"orders": {}}
        if open_px is not None:
            self._ledger["orders"]["o"] = {"market": OWN, "state": X.LIVE,
                                           "qty": "1", "filled_qty": "0",
                                           "price": open_px}

    def pending_settlement(self):
        if self.raise_:
            raise X.PendingSettlementUnreadable("LEDGER_UNREADABLE")
        return self.pend

    def inventory(self, m):
        return {C.UP: {"qty": D("1"), "cost": D("0.62")},
                C.DOWN: {"qty": D("0"), "cost": D("0")}}

    def fees_paid(self, m):
        return {C.UP: D("0.01")}


def _ctx(mp, ex, covers=lambda m, now: True, foreign=""):
    from src import l5_behaviour_probe as PROBE
    mp.setenv(PROBE.CAMPAIGN_DOC_ENV, "{}")
    mp.setenv(R.NOT_THIS_LANE_ENV, foreign)
    return R.own_pending_reserve_context(ex, LIVE_NOW, covers=covers)


def test_context_lists_own_campaign_market_at_worst_case(monkeypatch):
    got = _ctx(monkeypatch, FakeEx())
    assert list(got) == [OWN] and got[OWN]["worst_case_usd"] == "0.63"
    # an open order adds its unfilled notional at full price
    got = _ctx(monkeypatch, FakeEx(open_px="0.40"))
    assert got[OWN]["worst_case_usd"] == "1.03"


def test_context_excludes_foreign_and_non_campaign(monkeypatch):
    assert _ctx(monkeypatch, FakeEx(), foreign=OWN) == {}
    assert _ctx(monkeypatch, FakeEx(), covers=lambda m, n: False) == {}


def test_context_unreadable_ledger_is_strict(monkeypatch):
    assert _ctx(monkeypatch, FakeEx(raise_=True)) is None


def test_context_without_campaign_is_strict(monkeypatch):
    from src import l5_behaviour_probe as PROBE
    monkeypatch.delenv(PROBE.CAMPAIGN_DOC_ENV, raising=False)
    assert R.own_pending_reserve_context(FakeEx(), LIVE_NOW,
                                         covers=lambda m, n: True) is None


# ------------------------------------------- account_risk: room unchanged

TR_OWN = "cpc-btc-updown-5m-2026-11-12-1455z"   # closed 30 s before TR.NOW


def _risk(mp, rows, own_pending):
    from src import l5_account_snapshot as SNAP
    for k, v in TA._tr_env().items():
        mp.setenv(k, v)
    d = TR.risk_doc()
    d["account_risk"][SNAP.BLOCK_KEY] = snap(rows, TR.NOW)["account_risk"][
        SNAP.BLOCK_KEY]
    return R.account_risk(url="http://15m/registry", now=TR.NOW,
                          own_unaccounted=D(0), fetch=lambda u: d,
                          own_pending=own_pending)


def test_account_risk_allows_own_pending_with_room_unchanged(monkeypatch,
                                                             capsys):
    rows = [dict(TA.ROW_OLD), own_row(m=TR_OWN)]
    strict = _risk(monkeypatch, rows, None)
    assert strict["ok"] is False
    assert strict["reason"] == ("ACCOUNT_SNAPSHOT:RESERVE_ALLOWLIST:"
                                "ITEM_COUNT_MISMATCH")
    got = _risk(monkeypatch, rows,
                lambda: {TR_OWN: {"worst_case_usd": "0.30"}})
    assert got["ok"] is True, got
    base = R.account_risk(url="http://15m/registry", now=TR.NOW,
                          own_unaccounted=D(0),
                          fetch=lambda u: TR.risk_doc())
    assert got["loss_room_usd"] == base["loss_room_usd"]
    assert "L5_BTC5M_RESERVE_CLASSIFICATION" in capsys.readouterr().out


def test_account_risk_context_error_is_strict(monkeypatch):
    def boom():
        raise RuntimeError("x")
    rows = [dict(TA.ROW_OLD), own_row(m=TR_OWN)]
    got = _risk(monkeypatch, rows, boom)
    assert got["reason"] == ("ACCOUNT_SNAPSHOT:RESERVE_ALLOWLIST:"
                             "ITEM_COUNT_MISMATCH")


# ---------------------- production runner + executor, simulated venue

def test_production_runner_late_window_own_pending_keeps_trading(
        tmp_path, monkeypatch):
    """Drive the real Session + Btc5mExecutor through the fix2 harness. From
    240 s into the window the publisher shows the pinned item AND this
    window's own inventory at its worst case (2 items). Orders continue;
    the classification names the window's own pending settlement."""
    import test_l5_btc5m_winwin_live_fix2 as F
    from src import l5_account_snapshot as SNAP
    sim = F.Sim(tmp_path, monkeypatch, F.one_way)
    a = TA.allowlist(campaign_id=F.CID, issued_utc="2026-12-12T00:00:00Z",
                     expires_utc="2026-12-13T00:00:00Z")
    for k, v in TA.env(a, cid=F.CID).items():
        monkeypatch.setenv(k, v)
    seen = []

    def fetch(now):
        rows = [dict(HIST)]
        ctx = R.own_pending_reserve_context(sim.ex, now) or {}
        w = D(ctx.get(F.M0, {}).get("worst_case_usd") or "0")
        late = (now - F.T0).total_seconds() >= 240
        if late and w > 0:
            rows.append(own_row(m=F.M0, usd=str(-w)))
        d = TR.risk_doc(utc_day=now.strftime("%Y-%m-%d"))
        d["as_of_utc"] = (now - dt.timedelta(seconds=1)).isoformat()
        d["account_risk"]["venue_basis"]["summary"]["as_of"] = (
            now - dt.timedelta(seconds=600)).isoformat()
        d["account_risk"][SNAP.BLOCK_KEY] = snap(rows, now)["account_risk"][
            SNAP.BLOCK_KEY]
        return d

    def risk_fn(now, own):
        r = R.account_risk(
            url="http://15m/registry", now=now, own_unaccounted=own,
            fetch=lambda u: fetch(now),
            own_pending=lambda: R.own_pending_reserve_context(sim.ex, now))
        strict = R.account_risk(
            url="http://15m/registry", now=now, own_unaccounted=own,
            fetch=lambda u: fetch(now))
        seen.append((now, r, strict))
        return r

    sim.session.risk_fn = risk_fn
    sim.session.run()
    late = [(t, r, st) for t, r, st in seen if (t - F.T0).total_seconds() >= 240
            and (t - F.T0).total_seconds() < 300]
    assert late, "no late-window risk checks"
    two = [(r, st) for _, r, st in late
           if len((r.get("reserve_allowlist") or {}).get(
               "classification") or []) == 2]
    assert two, [r.get("reason") for _, r, _s in late]
    for r, st in two:
        # the live block, reproduced by the strict reading of the same doc
        assert st["reason"] == ("ACCOUNT_SNAPSHOT:RESERVE_ALLOWLIST:"
                                "ITEM_COUNT_MISMATCH"), st
        assert r["ok"] is True, r
        cls = {c["market"]: c["class"]
               for c in r["reserve_allowlist"]["classification"]}
        assert cls[F.M0] == "OWN_PENDING_SETTLEMENT"
        # worst case still counted: reserve total includes the own row
        assert D(r["reserve_allowlist"]["own_pending_usd"]) < 0
    assert not [r for _, r, _s in seen
                if "ITEM_COUNT_MISMATCH" in str(r.get("reason"))]
