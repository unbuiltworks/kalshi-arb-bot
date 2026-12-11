"""Campaign loss attribution by membership (2026-12-11).

Live defect: the halt document's started_utc was the package build time, so
a package prepared while the previous campaign ran charged that campaign's
later settlements to the new allowance. With `member_markets` only this
campaign's own windows count; other markets stay reserved while unsettled.
"""
import datetime as dt
import importlib.util
import json
import pathlib
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_controller as C
from tests.test_l5_btc5m_campaign_loss_halt import (
    NOW, START, A, B, C_, doc, hist)

PRIOR = "cpc-btc-updown-5m-2026-11-21-2340z"     # previous campaign's window
STOP = {"stop_consecutive_losses": 2, "stop_loss_per_window_usd": "0.10"}


def v(d, h, now=NOW):
    return X.campaign_loss_verdict(d, h, now)


def mdoc(venue=None, members=(A, B, C_), **over):
    return doc(venue, member_markets=list(members), **over)


def row(at, pnl):
    return {"at": at, "pnl": D(pnl)}


def test_prior_campaign_window_settling_late_is_not_counted():
    h = hist(**{A: "-0.10"})
    h[PRIOR] = row(NOW - dt.timedelta(minutes=1), "-0.154")   # after issue
    old = v(doc({A: "-0.10"}), dict(h))
    new = v(mdoc({A: "-0.10"}), dict(h))
    assert D(old["lost_usd"]) == D("0.254")          # the live defect
    assert new["ok"] and D(new["lost_usd"]) == D("0.10")
    assert PRIOR not in new["markets"] and new["attribution"] == "MEMBERSHIP"


def test_overlapping_preparation_prior_settled_before_issue_not_refused():
    #: built 15:35Z while the previous campaign ran: its window settled in
    #: (started, issued] -- legacy refuses NOT_RECONCILED, membership ignores
    h = hist(**{A: "-0.05"})
    h[PRIOR] = row(NOW - dt.timedelta(minutes=20), "-0.30")
    assert v(doc({A: "-0.05"}), h)["reason"] == "CAMPAIGN_RESULT_NOT_RECONCILED"
    r = v(mdoc({A: "-0.05"}), h)
    assert r["ok"] and D(r["lost_usd"]) == D("0.05")


def test_member_settling_late_or_before_start_is_counted():
    h = {C_: row(NOW - dt.timedelta(minutes=2), "-0.20"),
         A: row(START - dt.timedelta(hours=1), "-0.15")}
    r = v(mdoc({A: "-0.15"}), h)
    assert r["ok"] and D(r["lost_usd"]) == D("0.35")


def test_member_settling_after_expiry_counts_when_judged_later():
    #: a later document of the same campaign (re-issued) still sees it
    late = NOW + dt.timedelta(hours=2)
    h = {A: row(late, "-0.40")}
    d = mdoc(issued_utc=(late - dt.timedelta(minutes=5)).isoformat(),
             expires_utc=(late + dt.timedelta(minutes=30)).isoformat())
    r = v(d, h, now=late + dt.timedelta(minutes=1))
    assert D(r["lost_usd"]) == D("0.40")


def test_member_settled_before_issue_must_still_be_reconciled():
    h = hist(**{B: "-0.10"})
    assert v(mdoc(), h)["reason"] == "CAMPAIGN_RESULT_NOT_RECONCILED"


def test_consecutive_stop_uses_only_member_windows():
    h = hist(**{A: "-0.20", B: "-0.20"})
    h[PRIOR] = row(START + dt.timedelta(minutes=30), "-0.20")
    #: legacy: PRIOR is between A and B -> 3-run; members: A, B only (2)
    r = v(mdoc({A: "-0.20", B: "-0.20"}, members=(A, C_), **STOP),
          dict(h, **{}))
    assert r["reason"] == "CAMPAIGN_LOSS_HALT_MEMBERSHIP_MALFORMED"  # B not member
    h2 = {A: h[A], PRIOR: h[PRIOR],
          C_: row(NOW - dt.timedelta(minutes=2), "0.05")}
    legacy = v(doc({A: "-0.20", PRIOR: "-0.20"}, **STOP), h2)
    assert legacy["reason"] == X.CONSEC_STOP_REASON
    r = v(mdoc({A: "-0.20"}, members=(A, C_), **STOP), h2)
    assert r["ok"] and r["consecutive_losses_now"] == 0


@pytest.mark.parametrize("bad", [[], "x", [A, A], [A, ""], [A, 3], [" " + A],
                                 None, {A: 1}])
def test_malformed_membership_refuses(bad):
    r = v(doc(member_markets=bad), hist())
    assert not r["ok"]
    assert r["reason"] == "CAMPAIGN_LOSS_HALT_MEMBERSHIP_MALFORMED"


def test_venue_result_for_a_non_member_refuses():
    r = v(mdoc({PRIOR: "-0.10"}), hist())
    assert r["reason"] == "CAMPAIGN_LOSS_HALT_MEMBERSHIP_MALFORMED"


def test_old_format_document_is_unchanged():
    assert X.campaign_members(doc()) is None
    h = hist(**{A: "-0.10", C_: "-0.20"})
    r = v(doc({A: "-0.10"}), h)
    assert r["ok"] and D(r["lost_usd"]) == D("0.30")
    assert "attribution" not in r


def test_restart_recomputes_the_same_verdict_from_the_ledger(tmp_path):
    p = tmp_path / "ledger.json"
    ex = X.Btc5mExecutor(None, str(p))
    ex._ledger["settled"][A] = {"settled_at": (NOW - dt.timedelta(
        minutes=1)).isoformat(), "settlement_pnl": "-0.10"}
    ex._ledger["settled"][PRIOR] = {"settled_at": (NOW - dt.timedelta(
        minutes=1)).isoformat(), "settlement_pnl": "-0.30"}
    assert ex._save_or_halt()
    d = mdoc()
    first = v(d, ex.settled_history())
    again = X.Btc5mExecutor(None, str(p))
    second = v(d, again.settled_history())
    assert first == second and first["ok"]
    assert D(first["lost_usd"]) == D("0.10")


class _Inv:
    def __init__(self, book):
        self.book = book
        self._ledger = {"orders": {}}

    def pending_settlement(self):
        return list(self.book)

    def inventory(self, m):
        u, uc, d, dc = (D(x) for x in self.book[m])
        return {C.UP: {"qty": u, "cost": uc}, C.DOWN: {"qty": d, "cost": dc}}


def test_prior_campaign_unsettled_inventory_stays_reserved():
    #: pending_worst_case_usd is not campaign-scoped: a prior campaign's
    #: unsettled one-sided inventory is reserved in full
    pw = X.Btc5mExecutor.pending_worst_case_usd(
        _Inv({PRIOR: ("1", "0.30", "0", "0")}), exclude=A)
    assert pw == D("0.30")


def _pkg_module():
    path = pathlib.Path(__file__).resolve().parents[1] / "scripts" \
        / "l5_btc5m_arming_package.py"
    spec = importlib.util.spec_from_file_location("_l5pkg_attr", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_generator_writes_membership_equal_to_probe_markets():
    P = _pkg_module()
    t0 = dt.datetime(2026, 12, 11, 16, 5, tzinfo=dt.timezone.utc)
    pkg = P.build(t0, "attr-test", "dep", t0 - dt.timedelta(minutes=30),
                  loss_usd="2.00")
    halt = json.loads(pkg["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
    probe = json.loads(pkg["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    assert halt["member_markets"] == probe["markets"]
    assert X.campaign_members(halt) == frozenset(probe["markets"])
