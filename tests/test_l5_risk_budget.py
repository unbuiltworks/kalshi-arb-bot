"""Unified forward risk budget: CAS, capital at risk, durability, gates."""
from __future__ import annotations

import datetime as dt
import json
import multiprocessing as mp
import pathlib
from decimal import Decimal as D

import pytest

from src import l5_risk_budget as RB
from src import l5_risk_budget_history as H
from src import l5_risk_budget_sports_client as SC

UTC = dt.timezone.utc
START = dt.datetime(2026, 12, 8, 0, 0, tzinfo=UTC)
NOW = START + dt.timedelta(hours=10)
KEY = "test-secret"


def record(**kw):
    r = {"budget_id": "b1", "rev": 1, "start_utc": START.isoformat(),
         "expires_utc": (START + dt.timedelta(days=14)).isoformat(),
         "total_loss_budget_usd": "10", "daily_loss_limit_usd": "4",
         "max_campaign_loss_usd": "3", "max_account_risk_usd": "6",
         "replenish_from_profit": False, "unresolved_rows": [],
         "unresolved_bound_usd_per_share": "1.00"}
    r.update(kw)
    return RB.sign(r, KEY)


def env(mode="enforce", **kw):
    return {RB.MODE_ENV: mode, RB.KEY_ENV: KEY,
            RB.RECORD_ENV: json.dumps(record(**kw)), RB.SWITCH_N_ENV: "1"}


@pytest.fixture
def f(tmp_path):
    return str(tmp_path / "resv.json")


def sync(f, e, lane="btc5m", rows=None, now=NOW):
    return RB.sync_settlements(lane=lane, rows=rows or {}, now=now, env=e,
                               file_path=f)


def res(f, e, key, usd, lane="btc5m", now=NOW, campaign="c1"):
    return RB.reserve(lane=lane, key=key, usd=usd, now=now, env=e,
                      file_path=f, campaign=campaign)


class TestRecord:
    def test_valid(self):
        assert RB.load_record(env())[0]["budget_id"] == "b1"

    @pytest.mark.parametrize("kw,why", [
        ({"total_loss_budget_usd": "10.01"}, "TOTAL"),
        ({"daily_loss_limit_usd": "5"}, "DAILY"),
        ({"max_campaign_loss_usd": "3.5"}, "CAMPAIGN"),
        ({"max_account_risk_usd": "7"}, "ACCOUNT_RISK"),
        ({"expires_utc": (START + dt.timedelta(days=15)).isoformat()}, "14D"),
        ({"unresolved_rows": [{"key": "x", "qty": None}]}, "QTY_UNKNOWN")])
    def test_above_ceiling_or_unbounded_refuses(self, kw, why):
        rec, reason = RB.load_record(env(**kw))
        assert rec is None and why in reason

    def test_tampered_record_refuses(self, f):
        e = env()
        doc = json.loads(e[RB.RECORD_ENV])
        doc["total_loss_budget_usd"] = "9"
        e[RB.RECORD_ENV] = json.dumps(doc)
        assert RB.status(NOW, e, f)["reason"] == "RECORD_SIGNATURE_INVALID"

    def test_missing_record_or_key_fails_closed(self, f):
        assert RB.status(NOW, {RB.MODE_ENV: "enforce"}, f)["ok"] is False
        e = env()
        del e[RB.KEY_ENV]
        assert RB.status(NOW, e, f)["reason"] == "RECORD_KEY_UNSET"


class TestCapitalAtRisk:
    def test_paired_floor_nonnegative_reserves_zero(self):
        held = {"UP": {"qty": "10", "cost": "4.5"},
                "DOWN": {"qty": "10", "cost": "5.0"}}
        assert RB.market_risk(held, fees_usd="0.3") == 0

    def test_paired_but_fees_push_floor_negative(self):
        held = {"UP": {"qty": "10", "cost": "4.9"},
                "DOWN": {"qty": "10", "cost": "5.0"}}
        assert RB.market_risk(held, fees_usd="0.2") == D("0.1")

    def test_unmatched_leg_full_cost(self):
        assert RB.market_risk({"UP": {"qty": "10", "cost": "4.5"}}) == D("4.5")

    def test_resting_worst_case_if_filled(self):
        held = {"UP": {"qty": "10", "cost": "4.5"}}
        rest = [{"side": "DOWN", "qty": "10", "price": "0.50"}]
        # if DOWN fills: paired at 9.5 -> floor +0.5; UP alone loses 4.5;
        # worst: UP loses (DOWN not filled)... with DOWN filled and UP wins
        # pay 10-4.5-5=0.5; DOWN wins: 10-9.5=0.5; UP-only, DOWN wins: -4.5
        assert RB.market_risk(held, rest) == D("4.5")
        assert RB.market_risk({}, [{"side": "UP", "qty": "4", "price": "0.4"},
                                   {"side": "DOWN", "qty": "4", "price": "0.5"}]
                              ) == D("2.0")

    def test_unresolved_rows_at_one_dollar_per_share(self, f):
        e = env(unresolved_rows=[{"key": "gold-0145z", "qty": "2"},
                                 {"key": "u2", "qty": "1.5"}])
        sync(f, e)
        st = RB.status(NOW, e, f)
        assert D(st["unresolved_reserve_usd"]) == D("3.5")
        # min(total 10, daily 4, account 6) - 3.5 pending
        assert D(st["room_usd"]) == D("0.5")
        assert res(f, e, "k", "0.6")["reason"] == "WOULD_EXCEED_ROOM"


class TestLimits:
    def test_pending_bounded_by_min_of_daily_and_account_and_campaign(self, f):
        """Pending risk <= min(daily left 4, account 6): worst case can
        never exceed the day's loss limit. Campaign cap 3."""
        e = env()
        sync(f, e)
        sync(f, e, lane="sports")
        assert res(f, e, "a", "3")["ok"]
        assert res(f, e, "b", "0.01")["reason"] == "WOULD_EXCEED_CAMPAIGN"
        assert res(f, e, "c", "1", lane="sports", campaign="c2")["ok"]
        assert res(f, e, "d", "0.01", lane="sports",
                   campaign="c3")["reason"] == "WOULD_EXCEED_ROOM"

    def test_account_cap_binds_when_below_daily(self, f):
        e = env(max_account_risk_usd="2")
        sync(f, e)
        assert res(f, e, "a", "2")["ok"]
        assert res(f, e, "b", "0.01", campaign="c2")["reason"] \
            == "WOULD_EXCEED_ROOM"

    def test_daily_four_then_rollover_resets_day_not_consumed(self, f):
        e = env()
        sync(f, e, rows={"m1": {"at": NOW.isoformat(), "pnl": "-2.5",
                                "campaign": "c1"},
                         "m2": {"at": NOW.isoformat(), "pnl": "-1.5",
                                "campaign": "c2"}})
        st = RB.status(NOW, e, f)
        assert st["reason"] == "DAILY_LOSS_EXHAUSTED"
        assert st["signal"] == "CANCEL_RECONCILE"
        tomorrow = NOW + dt.timedelta(days=1)
        sync(f, e, now=tomorrow)
        st = RB.status(tomorrow, e, f)
        assert st["ok"] and D(st["consumed_usd"]) == 4
        assert D(st["day_loss_usd"]) == 0 and D(st["room_usd"]) == 4

    def test_profit_does_not_replenish_by_default(self, f):
        e = env()
        sync(f, e, rows={"m1": {"at": NOW.isoformat(), "pnl": "-2"},
                         "m2": {"at": NOW.isoformat(), "pnl": "+5"}})
        assert D(RB.status(NOW, e, f)["consumed_usd"]) == 2

    def test_profit_replenishes_only_with_flag(self, f):
        e = env(replenish_from_profit=True)
        sync(f, e, rows={"m1": {"at": NOW.isoformat(), "pnl": "-2"},
                         "m2": {"at": NOW.isoformat(), "pnl": "+5"}})
        assert D(RB.status(NOW, e, f)["consumed_usd"]) == 0

    def test_pre_start_history_is_not_consumed(self, f):
        e = env()
        sync(f, e, rows={"old": {"at": (START - dt.timedelta(days=1))
                                 .isoformat(), "pnl": "-90.5407"}})
        assert D(RB.status(NOW, e, f)["consumed_usd"]) == 0


class TestExhaustionExpiryDurability:
    def test_exhaustion_disarms_persistently(self, f):
        e = env()
        for d in range(3):
            t = NOW + dt.timedelta(days=d)
            sync(f, e, now=t, rows={"m%d" % d: {"at": t.isoformat(),
                                                "pnl": "-3.9"}})
        t = NOW + dt.timedelta(days=3)
        st = RB.status(t, e, f)
        assert st["reason"] == "DISARMED:EXHAUSTED"
        assert st["signal"] == "DISARM_CANCEL_RECONCILE"
        # a later "restart" (fresh call, any day) stays disarmed
        assert RB.status(t + dt.timedelta(days=1), e, f)["reason"] \
            == "DISARMED:EXHAUSTED"
        assert res(f, e, "k", "0.1", now=t)["ok"] is False

    def test_expiry_disarms_and_persists(self, f):
        e = env()
        late = START + dt.timedelta(days=14, seconds=1)
        assert RB.status(late, e, f)["reason"] == "DISARMED:EXPIRED"
        doc = json.load(open(f))
        assert doc["risk_budget"]["disarmed"]["reason"] == "EXPIRED"

    def test_restart_keeps_holds_and_consumed(self, f):
        e = env()
        sync(f, e, rows={"m1": {"at": NOW.isoformat(), "pnl": "-1"}})
        res(f, e, "k1", "2")
        # "restart": nothing in memory, read back from the file
        st = RB.status(NOW + dt.timedelta(minutes=1), e, f)
        assert D(st["held_usd"]) == 2 and D(st["consumed_usd"]) == 1
        assert res(f, e, "k1", "2")["already_held"] is True

    def test_consumed_never_decreases(self, f):
        e = env()
        sync(f, e, rows={"m1": {"at": NOW.isoformat(), "pnl": "-1"}})
        sync(f, e, rows={"m1": {"at": NOW.isoformat(), "pnl": "-0.5"}})
        assert RB.status(NOW, e, f)["reason"] == "CONSUMED_WOULD_DECREASE"

    def test_stale_sync_of_a_lane_holding_risk_refuses_everyone(self, f):
        e = env()
        sync(f, e)
        sync(f, e, lane="sports")
        res(f, e, "k1", "1")
        later = NOW + dt.timedelta(seconds=RB.MAX_SYNC_AGE_S + 5)
        sync(f, e, lane="sports", now=later)
        assert res(f, e, "s1", "1", lane="sports",
                   now=later)["reason"] == "STALE_LANE_SYNC:btc5m"

    def test_never_synced_lane_refused(self, f):
        assert res(f, env(), "k", "1")["reason"] == "LANE_NEVER_SYNCED"

    def test_corrupt_file_refuses(self, f):
        pathlib.Path(f).write_text("{not json")
        assert RB.status(NOW, env(), f)["reason"] == "FILE_UNREADABLE"

    def test_settle_markets_shrinks_to_floor_never_grows(self, f):
        e = env()
        sync(f, e)
        RB.reserve(lane="btc5m", key="a", usd="1", market="M", now=NOW,
                   env=e, file_path=f)
        RB.reserve(lane="btc5m", key="b", usd="1", market="M", now=NOW,
                   env=e, file_path=f)
        RB.settle_markets(lane="btc5m", risk_by_market={"M": D("1.2")},
                          now=NOW, env=e, file_path=f)
        assert D(RB.status(NOW, e, f)["held_usd"]) == D("1.2")
        RB.settle_markets(lane="btc5m", risk_by_market={"M": D("0")},
                          now=NOW, env=e, file_path=f)
        assert D(RB.status(NOW, e, f)["held_usd"]) == 0

    def test_legacy_holds_untouched(self, f):
        from src import l5_shared_reservation as R
        R.reserve(lane="BTC5M", key="x", usd="1", now=NOW, file_path=f)
        sync(f, env())
        assert R.aggregate(f)["usd"] == D("1")


def _worker(args):
    f, e, lane, n = args
    return sum(1 for i in range(n)
               if RB.reserve(lane=lane, key="%s-%d" % (lane, i), usd="0.50",
                             now=NOW, env=e, file_path=f,
                             campaign=lane).get("ok"))


def test_four_concurrent_lanes_cannot_double_spend(f):
    """Effective cap min(daily 4, account 6) = $4, 4 lanes x 10 x $0.50:
    exactly 8 admitted, never more."""
    e = env()
    for ln in ("a", "b", "c", "d"):
        sync(f, e, lane=ln)
    ctx = mp.get_context("fork")
    with ctx.Pool(4) as p:
        got = p.map(_worker, [(f, e, ln, 10) for ln in ("a", "b", "c", "d")])
    assert sum(got) == 8
    st = RB.status(NOW, e, f)
    assert D(st["held_usd"]) == 4 and D(st["room_usd"]) == 0


class TestOverlayAndMigration:
    legacy_cum = {"ok": False, "reason": "ACCOUNT_CUMULATIVE_LOSS_CEILING",
                  "daily_halt_usd": "50", "utc_day_realized_usd": "0"}

    def test_off_is_legacy_unchanged(self, f):
        e = env(mode="off")
        assert RB.overlay(self.legacy_cum, lane="btc5m", now=NOW, env=e,
                          file_path=f) == self.legacy_cum

    def test_shadow_legacy_decides_and_logs(self, f):
        e = env(mode="shadow")
        sync(f, e)
        out = RB.overlay(self.legacy_cum, lane="btc5m", now=NOW, env=e,
                         file_path=f)
        assert out["ok"] is False
        assert out["risk_budget_shadow"]["class"] == "EXPLAINED_SUPERSEDED"
        assert out["risk_budget_shadow"]["enforcing"] is False

    def test_enforce_waits_for_evidence_then_supersedes(self, f):
        e = env()
        e[RB.SWITCH_N_ENV] = "3"
        sync(f, e)
        outs = [RB.overlay(self.legacy_cum, lane="btc5m", now=NOW, env=e,
                           file_path=f) for _ in range(3)]
        assert [o["ok"] for o in outs] == [False, False, False]
        assert RB.enforcing(NOW, e, f)
        out = RB.overlay(self.legacy_cum, lane="btc5m", now=NOW, env=e,
                         file_path=f, daily_room_usd="50")
        assert out["ok"] is True and D(out["loss_room_usd"]) == 4
        assert out["superseded_legacy_reason"] \
            == "ACCOUNT_CUMULATIVE_LOSS_CEILING"
        # one-flag rollback
        e[RB.MODE_ENV] = "shadow"
        assert RB.overlay(self.legacy_cum, lane="btc5m", now=NOW, env=e,
                          file_path=f)["ok"] is False

    def test_unexplained_resets_the_counter(self, f):
        e = env()
        e[RB.SWITCH_N_ENV] = "2"
        sync(f, e)
        RB.record_shadow(lane="x", cls="AGREE", recon_ok=True, now=NOW,
                         env=e, file_path=f)
        r = RB.record_shadow(lane="x", cls="UNEXPLAINED", recon_ok=True,
                             now=NOW, env=e, file_path=f)
        assert r["consecutive"] == 0 and not r["switched"]
        r = RB.record_shadow(lane="x", cls="AGREE", recon_ok=False, now=NOW,
                             env=e, file_path=f)
        assert r["consecutive"] == 0

    def test_non_superseded_refusal_still_refuses_when_enforcing(self, f):
        e = env()
        sync(f, e)
        RB.overlay(self.legacy_cum, lane="btc5m", now=NOW, env=e, file_path=f)
        assert RB.enforcing(NOW, e, f)
        out = RB.overlay({"ok": False, "reason": "ACCOUNT_DAILY_LOSS_HALT"},
                         lane="btc5m", now=NOW, env=e, file_path=f)
        assert out["ok"] is False and out["reason"] == "ACCOUNT_DAILY_LOSS_HALT"

    def test_budget_refusal_carries_cancel_signal(self, f):
        e = env()
        sync(f, e)
        RB.overlay(self.legacy_cum, lane="btc5m", now=NOW, env=e, file_path=f)
        late = START + dt.timedelta(days=15)
        out = RB.overlay(self.legacy_cum, lane="btc5m", now=late, env=e,
                         file_path=f)
        assert out["ok"] is False
        assert out["risk_budget_signal"] == "DISARM_CANCEL_RECONCILE"


class TestHaltIndependence:
    @pytest.mark.parametrize("mod", ["l5_watchdog", "l5_halt_gate",
                                     "l5_halt_server",
                                     "l5_emergency_halt_marker"])
    def test_halt_code_does_not_import_the_budget(self, mod):
        src = pathlib.Path("src/%s.py" % mod).read_text()
        assert "l5_risk_budget" not in src

    def test_watchdog_halt_refuses_with_budget_room(self, f, monkeypatch):
        from src import l5_btc5m_runner as RN
        e = env()
        sync(f, e)
        RB.overlay(TestOverlayAndMigration.legacy_cum, lane="btc5m", now=NOW,
                   env=e, file_path=f)
        monkeypatch.setenv(RB.MODE_ENV, "enforce")
        for k, v in e.items():
            monkeypatch.setenv(k, v)
        monkeypatch.setenv("L5_SHARED_RESERVATION", f)
        assert RB.status(NOW)["ok"]
        out = RN.lifecycle_checks(
            ex=None, now=NOW, cid="c1", env=dict(e),
            risk_fn=lambda: {"ok": True},
            halt_fn=lambda: {"ok": False, "reason": "HALTED"})
        assert out["watchdog"]["ok"] is False
        assert out["exception"]["reason"] == "SUPERSEDED_BY_RISK_BUDGET"


class TestHistory:
    def test_components_reconcile(self):
        rep = H.report()
        assert rep["ok"] and rep["final"] is False
        assert not rep["unresolved_qty_known"]

    def test_mismatch_fails_loudly(self):
        h = dict(H.HISTORICAL, venue_basis_added_usd="-8.0655")
        assert any("venue_basis_lifetime_usd" in m for m in H.check(h))

    def test_script_exit_code(self):
        import subprocess
        import sys
        r = subprocess.run([sys.executable, "-m",
                            "scripts.l5_risk_budget_reconcile"],
                           capture_output=True, text=True)
        assert r.returncode == 0 and "NOT FINAL" in r.stderr


class TestSportsClient:
    def test_off_is_inert(self, monkeypatch):
        monkeypatch.delenv(RB.MODE_ENV, raising=False)
        assert SC.reserve(key="k", worst_case_usd="1", market="m",
                          campaign="c", now=NOW)["ok"] is True

    def test_enforce_without_volume_refuses(self, monkeypatch):
        monkeypatch.setenv(RB.MODE_ENV, "enforce")
        monkeypatch.delenv("L5_SHARED_RESERVATION", raising=False)
        assert SC.reserve(key="k", worst_case_usd="1", market="m",
                          campaign="c", now=NOW)["reason"] \
            == "RISK_BUDGET_NO_VOLUME"

    def test_enforcing_with_volume_uses_the_shared_cas(self, f, monkeypatch):
        e = env()
        for k, v in e.items():
            monkeypatch.setenv(k, v)
        monkeypatch.setenv("L5_SHARED_RESERVATION", f)
        SC.sync(settled={}, risk_by_market={}, now=NOW)
        RB.record_shadow(lane="sports", cls="AGREE", recon_ok=True, now=NOW)
        assert SC.reserve(key="k", worst_case_usd="2.5", market="m",
                          campaign="c", now=NOW)["ok"] is True
        assert SC.reserve(key="k2", worst_case_usd="1", market="m",
                          campaign="c", now=NOW)["reason"] \
            == "WOULD_EXCEED_CAMPAIGN"
