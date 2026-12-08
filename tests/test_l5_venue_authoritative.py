"""Venue-authoritative loss figure: Dec 7 fixture, fail-closed matrix,
double-count prevention, idempotent replay and restart safety."""
import copy
import datetime as dt
import json
import os
from decimal import Decimal as D

import pytest

from src import l5_account_journal as AJ
from src import l5_venue_authoritative as VA
from src import l5_venue_authoritative_publish as VAP

HERE = os.path.dirname(os.path.abspath(__file__))
AUDIT = os.path.join(HERE, "..", "analysis", "l5", "account_journal",
                     "cash_rows_audit_2026-12-07.json")
TYPE = {"ACTIVITY_TYPE_TRANSFER": "TRANSFER",
        "ACTIVITY_TYPE_TAKER_FEE_REBATE": "REBATE",
        "ACTIVITY_TYPE_REFERRAL_BONUS": "BONUS",
        "ACTIVITY_TYPE_ACCOUNT_DEPOSIT": "DEPOSIT"}
NOW = dt.datetime(2026, 12, 7, 21, 30, tzinfo=dt.timezone.utc)
CASH_T = "2026-12-07T21:26:00Z"
PASS_T = "2026-12-07T21:26:30Z"


def audit_rows():
    with open(AUDIT) as fh:
        return json.load(fh)["rows"]


def flows():
    return [{"key": "cash:%s" % tid, "category": TYPE[t], "usd": D(a),
             "time": tm, "sign_verified": TYPE[t] != "TRANSFER"}
            for t, tid, tm, a in audit_rows()]


def journal(**kw):
    return dict({"corrupt": None, "full_pass_utc": PASS_T,
                 "last_pass_utc": PASS_T}, **kw)


def register():
    return VAP.load_register()


def build(**over):
    kw = dict(now=NOW, sequence=1, ceiling="85", cash_usd="293.4641",
              cash_read_utc=CASH_T, flows=flows(), unreadable_keys=[],
              paid_earnings_usd="18.06", journal=journal(),
              register=register())
    kw.update(over)
    return VA.compute(**kw)


# ------------------------------------------------------- the Dec 7 figures

def test_dec7_fixture_exact():
    b = build()
    assert b["status"] == "OK", b
    assert b["equity_change_since_anchor_usd"] == "-44.8815"
    assert b["non_trade_flows_by_class"] == {
        "EXTERNAL_CAPITAL": "0", "INTERNAL_TRANSFER": "18.06",
        "PROMOTIONAL_BONUS": "10", "STRATEGY_INCENTIVE": "1.31"}
    assert D(b["trading_only_usd"]) == D("-74.2515")
    assert D(b["incentives"]["confirmed_usd"]) == D("19.37")
    assert D(b["net_strategy_usd"]) == D("-54.8815")
    assert D(b["lifetime_for_ceiling_usd"]) == D("-74.2515")
    assert D(b["headroom_usd"]) == D("10.7485")
    # the identity closes to the cent
    assert D("338.3456") + 10 + D("18.06") + D("1.31") - D("74.2515") \
        == D("293.4641")
    v = VA.evaluate(b, now=NOW, ceiling="85")
    assert v["ok"] and D(v["headroom_usd"]) == D("10.7485")


def test_headroom_never_above_ceiling_and_gains_not_netted():
    b = build(cash_usd="500")
    assert D(b["trading_only_usd"]) > 0
    assert D(b["headroom_usd"]) == D("85")


def test_incentives_never_raise_headroom():
    a, b = build(paid_earnings_usd="0"), build(paid_earnings_usd="1000")
    assert a["headroom_usd"] == b["headroom_usd"] == "10.7485"
    assert a["incentives"]["transfers_not_matched_usd"] == "18.06"


def test_ceiling_preserved_lower_honoured_higher_refused():
    assert build(ceiling="80")["headroom_usd"] == "5.7485"
    assert build(ceiling="85.01")["reason"] == "CEILING_ABOVE_AUTHORIZED"


def test_anchor_is_pinned_not_read_from_ledger():
    assert VA.ANCHOR_UTC == "2026-11-16T00:11:52Z"
    assert VA.ANCHOR_CASH_USD == D("338.3456")
    b = build()
    blk = copy.deepcopy(b)
    blk["anchor"]["utc"] = "2026-12-07T21:26:00Z"
    assert not VA.evaluate(VA.seal(blk), now=NOW)["ok"]


# --------------------------------------------------- double-count prevention

def test_same_venue_row_twice_counts_once():
    f = flows()
    assert build(flows=f + copy.deepcopy(f))["headroom_usd"] == "10.7485"


def test_same_key_different_content_refuses():
    f = flows()
    bad = dict(f[0], usd=D("99"))
    assert build(flows=f + [bad])["reason"] == "CASH_ROW_KEY_CONFLICT"


def test_rows_before_anchor_or_after_cash_read_not_counted():
    late = {"key": "cash:late", "category": "TRANSFER", "usd": D("5"),
            "time": "2026-12-07T21:26:10Z"}
    assert build(flows=flows() + [late])["headroom_usd"] == "10.7485"


def test_unverified_transfer_sign_taken_as_inflow():
    f = flows() + [{"key": "cash:x", "category": "TRANSFER",
                    "usd": D("-2"), "time": "2026-12-01T00:00:00Z",
                    "sign_verified": False}]
    assert D(build(flows=f)["headroom_usd"]) == D("8.7485")


def test_register_reserve_counts_and_never_credits():
    r = register() + [{"id": "x", "status": "RESERVED", "effect_usd": "-1"}]
    assert build(register=r)["headroom_usd"] == "9.7485"
    r2 = register() + [{"id": "x", "status": "RESERVED", "effect_usd": "1"}]
    assert build(register=r2)["status"] == "REFUSED"


def test_publisher_earnings_are_match_evidence_not_cash(tmp_path):
    j = AJ.Journal(str(tmp_path))
    j.ingest([_raw(*r) for r in audit_rows()])
    j.ingest([{"id": "e1", "marketSlug": "m", "date": "2026-11-20",
               "updateTime": "2026-11-20T00:00:00Z",
               "status": "PAID", "reward": "18.06"}], source="earnings")
    ji = VAP.journal_inputs(j)
    assert ji["paid_earnings_usd"] == D("18.06")
    assert len(ji["flows"]) == 22


# ------------------------------------------------------- fail-closed matrix

@pytest.mark.parametrize("over,reason", [
    ({"ceiling": None}, "CEILING_UNREADABLE"),
    ({"journal": journal(corrupt="x")}, "JOURNAL_CORRUPT"),
    ({"journal": journal(full_pass_utc=None)}, "JOURNAL_NO_COMPLETE_PASS"),
    ({"journal": journal(full_pass_utc="2026-12-05T00:00:00Z")},
     "JOURNAL_COMPLETE_PASS_STALE"),
    ({"journal": journal(last_pass_utc=None)}, "JOURNAL_PASS_STALE"),
    ({"cash_usd": None}, "CASH_NOT_READ"),
    ({"cash_read_utc": None}, "CASH_NOT_READ"),
    ({"cash_read_utc": "2026-12-07T21:00:00Z"}, "CASH_STALE"),
    ({"journal": journal(last_pass_utc="2026-12-07T21:25:00Z")},
     "CASH_NEWER_THAN_JOURNAL_PASS"),
    ({"unreadable_keys": ["k"]}, "UNCLASSIFIED_CASH_ROWS:1"),
    ({"register": None}, "REGISTER_UNREADABLE"),
    ({"register": [{"id": "a", "status": "OPEN"}]}, "REGISTER_OPEN:a"),
    ({"flows": [{"key": "k", "category": "TRANSFER", "usd": "1"}]},
     "UNDATED_CASH_ROW"),
    ({"flows": [{"key": "k", "category": "WEIRD", "usd": "1",
                 "time": PASS_T}]}, "CASH_ROW_UNREADABLE"),
    ({"positions": {"m": {"UP": "x"}}, "positions_read_utc": CASH_T},
     "POSITIONS_UNREADABLE"),
])
def test_fail_closed_matrix(over, reason):
    b = build(**over)
    assert b["status"] == "REFUSED" and b["reason"] == reason
    assert "headroom_usd" not in b
    assert not VA.evaluate(b, now=NOW)["ok"]


@pytest.mark.parametrize("mut,reason", [
    (lambda b: b.pop("schema"), "SCHEMA"),
    (lambda b: b.__setitem__("headroom_usd", "50"), "SEAL_MISMATCH"),
])
def test_reader_refuses_tampering(mut, reason):
    b = dict(build())
    mut(b)
    assert VA.evaluate(b, now=NOW)["reason"].endswith(reason)


def test_reader_refuses_identity_break_even_when_resealed():
    b = dict(build(), headroom_usd="50")
    assert VA.evaluate(VA.seal(b), now=NOW)["reason"].endswith(
        "IDENTITY_FAILED")


def test_reader_staleness_sequence_and_ceiling_disagreement():
    b = build()
    assert VA.evaluate(b, now=NOW + dt.timedelta(seconds=31))[
        "reason"].endswith("STALE")
    assert VA.evaluate(b, now=NOW, last_sequence=2)["reason"].endswith(
        "SEQUENCE_WENT_BACKWARDS")
    assert VA.evaluate(b, now=NOW, ceiling="80")["reason"].endswith(
        "CEILING_DISAGREES_WITH_ACCOUNT_RISK")
    assert VA.from_risk(None, now=NOW)["ok"] is False
    assert VA.from_risk({"cumulative_loss_ceiling_usd": "85"},
                        now=NOW)["reason"].endswith("NOT_PUBLISHED")


def test_no_headroom_refuses():
    v = VA.evaluate(build(cash_usd="260"), now=NOW)
    assert v["ok"] is False
    assert v["reason"] == "ACCOUNT_CUMULATIVE_LOSS_CEILING"


def test_positions_valued_at_min_payoff_and_resting_holds_at_zero():
    b = build(positions={"m": {"UP": "3", "DOWN": "2"}},
              positions_read_utc=CASH_T)
    assert D(b["headroom_usd"]) == D("12.7485")
    stale = build(positions={"m": {"UP": "3", "DOWN": "2"}},
                  positions_read_utc="2026-12-07T20:00:00Z")
    assert stale["headroom_usd"] == "10.7485"


# ------------------------------------------- idempotent replay and restart

def _raw(t, tid, tm, amount):
    return {"type": t, "accountBalanceChange": {
        "transactionId": tid, "amount": {"value": amount, "currency": "USD"},
        "status": "COMPLETED", "time": tm}}


def _from_journal(j, st=None):
    st = st or VAP.State()
    boots = int(j.cursor.get("boots") or 0)
    st.note_cash(VA.when(CASH_T), "293.4641")
    j.cursor["full_pass_utc"] = j.cursor["last_pass_utc"] = PASS_T
    return VAP.build(st, journal=j, ceiling="85", now=NOW, boots=boots)


def test_idempotent_replay_and_restart(tmp_path):
    j = AJ.Journal(str(tmp_path))
    rows = [_raw(*r) for r in audit_rows()]
    j.ingest(rows)
    first = _from_journal(j)
    j.ingest(list(reversed(rows)))
    j.ingest(rows)
    again = _from_journal(j)
    j2 = AJ.Journal(str(tmp_path))                  # a restart
    after = _from_journal(j2)
    for b in (first, again, after):
        assert b["status"] == "OK", b
        assert b["headroom_usd"] == "10.7485"
        assert D(b["trading_only_usd"]) == D("-74.2515")
    assert after["sequence"] > first["sequence"]


def test_cash_read_newer_than_pass_uses_older_reading():
    st = VAP.State()
    st.note_cash(VA.when("2026-12-07T21:25:00Z"), "293.4641")
    st.note_cash(VA.when("2026-12-07T21:27:00Z"), "999")
    assert st.cash_before(VA.when(PASS_T)) == (
        "293.4641", VA.when("2026-12-07T21:25:00Z"))
    assert st.cash_before(VA.when("2026-12-07T21:00:00Z")) == (None, None)


def test_appending_an_anchor_note_does_not_move_the_figure():
    """No ledger state is an input: a new rebase entry cannot reinterpret
    history (the 8b13e56f failure mode)."""
    import inspect
    src = inspect.getsource(VA) + inspect.getsource(VAP)
    for word in ("accounting_rebase", "ACCOUNTING_REBASES", "cash_anchor",
                 "store.state"):
        assert word not in src


def test_both_lanes_get_identical_headroom():
    b = build()
    risk = {"cumulative_loss_ceiling_usd": "85", VA.BLOCK_KEY: b}
    sports = VA.from_risk(risk, now=NOW)
    btc5m = VA.from_risk(copy.deepcopy(risk), now=NOW)
    assert sports == btc5m and sports["headroom_usd"] == "10.7485"


def test_lane_mode_default_off():
    assert VA.lane_mode({}) == VA.OFF
    assert VA.lane_mode({VA.LANE_MODE_ENV: "enforce"}) == VA.ENFORCE
    assert VA.lane_mode({VA.LANE_MODE_ENV: "1"}) == VA.OFF
    assert VAP.publish_on({}) is False
