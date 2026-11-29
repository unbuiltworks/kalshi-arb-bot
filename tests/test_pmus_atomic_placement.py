"""Engine side of the atomic placement reservation
(PMUS_REQ_SCHED_ATOMIC_PLACE) and of PMUS_TWO_SIDED_SKIP_PREVIEW. Both
default off; fake venue and fake transport only."""
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from src import pmus_micro_executor as MX
from src import pmus_request_budget as RB
from src import pmus_request_scheduler as RS
from src import pmus_sports_two_sided as M
from tests.test_pmus_four_market import A, B, four  # noqa: F401
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    eng)


class Clock:
    t = 0.0

    def clock(self):
        return self.t

    def sleep(self, d):
        self.t += d


def _budget(e, v, **kw):
    c = Clock()
    b = RS.PriorityBudget(clock=c.clock, sleep=c.sleep, **kw)
    v.t = SimpleNamespace(budget=b)
    calls = []
    real = v.place

    def place(slug, side, px, qty, stage, post_only=True):
        # what the real venue does: preview, then the order, both signed
        b.acquire_route("normal", "POST", "/v1/order/preview")
        calls.append("preview")
        b.acquire_route("normal", "POST", "/v1/orders")
        calls.append("order")
        return real(slug, side, px, qty, stage, post_only)
    v.place = place
    return b, c, calls


def test_flags_default_off():
    assert RS.atomic_place() is False and M.SKIP_PREVIEW is False


def test_without_the_flag_a_starved_placement_wastes_its_preview(
        four, capsys):
    e, v = four
    b, c, calls = _budget(e, v)
    b._tokens = 2.0
    with pytest.raises(RB.BudgetDeferred):
        e.place(A, "YES", D("0.48"), D("2"), "rn1_open")
    assert calls == ["preview"]                   # sent, then no order
    assert v.orders == {} or all(o["slug"] != A for o in v.orders.values())


def test_with_the_flag_no_preview_is_sent_unless_the_order_is_budgeted(
        four, monkeypatch, capsys):
    e, v = four
    monkeypatch.setenv("PMUS_REQ_SCHED_ATOMIC_PLACE", "1")
    b, c, calls = _budget(e, v, sequence_wait_s=0.5)
    b._tokens = 2.0                               # 3 needed, 0.5 s is short
    with pytest.raises(RB.BudgetDeferred):
        e.place(A, "YES", D("0.48"), D("2"), "rn1_open")
    assert calls == []                            # nothing went out
    assert e.reserved_orders() == []              # released: never sent
    assert "deferred_by_request_budget" in capsys.readouterr().out
    b._tokens = 3.0
    e.place(A, "YES", D("0.48"), D("2"), "rn1_open")
    assert calls == ["preview", "order"]
    assert b.report()["tokens"] >= 1.0            # the cancel reserve
    assert len([o for o in e.b.m(A)["orders"].values() if o["open"]]) == 1


def test_a_completion_reserves_ahead_of_openings_and_keeps_its_wait(
        four, monkeypatch):
    e, v = four
    monkeypatch.setenv("PMUS_REQ_SCHED_ATOMIC_PLACE", "1")
    b, c, calls = _budget(e, v, sequence_wait_s=0.5)
    mk = e.b.m(A)
    mk["pos"], mk["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.90", "NO": "0"}
    b._tokens = 1.0                               # needs 2 s of refill
    t0 = c.t
    e.place(A, "NO", D("0.50"), D("2"), "two_sided_complete")
    assert calls == ["preview", "order"]
    assert 1.9 <= c.t - t0 <= 3.1                 # waited, not deferred
    assert b.stats["by_priority"]["completion"] == 2


def test_a_cancel_is_never_behind_a_reserved_placement(four, monkeypatch):
    e, v = four
    monkeypatch.setenv("PMUS_REQ_SCHED_ATOMIC_PLACE", "1")
    b, c, calls = _budget(e, v)
    e.place(A, "YES", D("0.48"), D("2"), "rn1_open")
    t0 = c.t
    b.acquire_route("critical", "POST", "/v1/order/x/cancel")
    assert c.t == t0 and b.stats["overdraft"]["cancel"] == 0


# ------------------------------------------------------------ skip preview
class Tr:
    def __init__(self, order_row=None, reject=False):
        self.calls, self.row, self.reject = [], order_row, reject

    def request(self, method, path, body=None, **kw):
        self.calls.append((method, path))
        if path == "/v1/orders":
            return {} if self.reject else {"id": "N1"}
        if path == "/v1/order/preview":
            return {"order": {"marketSlug": body["request"]["marketSlug"],
                              "tif": body["request"].get("tif")}}
        raise AssertionError(path)


@pytest.fixture
def lane(monkeypatch, tmp_path):
    """place_limit_buy with its public book read and intent files stubbed."""
    q1 = MX.q1
    monkeypatch.setattr(q1, "outcome_bbo",
                        lambda t, slug, side: {"bid": D("0.44"),
                                               "ask": D("0.50")})
    monkeypatch.setattr(q1, "persist_intent", lambda row: None)
    monkeypatch.setattr(q1, "ledger_append", lambda row: None)
    return q1


def test_default_still_previews_every_order(lane):
    t = Tr()
    assert MX.place_limit_buy(t, "aec-x", "YES", D("0.45"), D("2"),
                              "rn1_open") == "N1"
    assert [p for _m, p in t.calls] == ["/v1/order/preview", "/v1/orders"]


def test_preview_false_sends_only_the_order_and_a_rejection_still_raises(
        lane):
    t = Tr()
    assert MX.place_limit_buy(t, "aec-x", "YES", D("0.45"), D("2"),
                              "rn1_open", preview=False) == "N1"
    assert [p for _m, p in t.calls] == ["/v1/orders"]
    with pytest.raises(MX.Halt):
        MX.place_limit_buy(Tr(reject=True), "aec-x", "YES", D("0.45"),
                           D("2"), "rn1_open", preview=False)
    # the local post-only check is still made without a preview
    with pytest.raises(MX.Halt):
        MX.place_limit_buy(Tr(), "aec-x", "YES", D("0.50"), D("2"),
                           "rn1_open", preview=False)


def _venue(monkeypatch, lane, row, gt=None):
    v = object.__new__(M.Venue)
    v.micro, v.q1 = MX, SimpleNamespace(
        _order_status=lambda t, oid: row, RejectedNoFill=KeyError)
    v.t = Tr()
    cancelled = []
    v.cancel_fast = lambda oid, slug: cancelled.append(oid)
    monkeypatch.setattr(M, "order_good_till", lambda now=None: gt)
    monkeypatch.setattr(M, "SKIP_PREVIEW", True)
    return v, cancelled


def test_skip_preview_checks_the_first_order_then_trusts_the_kind(
        monkeypatch, lane):
    v, cancelled = _venue(monkeypatch, lane, {"marketSlug": "aec-x",
                                              "tif": "x"})
    assert v.place_tokens() == 1
    assert v._place("aec-x", "YES", D("0.45"), D("2"), "rn1_open") == "N1"
    assert [p for _m, p in v.t.calls] == ["/v1/orders"]   # no preview
    assert v._no_preview_ok == {"gtc"} and cancelled == []
    v._place("aec-x", "YES", D("0.45"), D("2"), "rn1_open")
    assert [p for _m, p in v.t.calls] == ["/v1/orders"] * 2


def test_skip_preview_wrong_market_cancels_and_restores_previews(
        monkeypatch, lane):
    v, cancelled = _venue(monkeypatch, lane, {"marketSlug": "aec-OTHER"})
    with pytest.raises(MX.Halt) as ei:
        v._place("aec-x", "YES", D("0.45"), D("2"), "rn1_open")
    assert "NO_PREVIEW_CHECK_FAILED" in str(ei.value)
    assert cancelled == ["N1"] and v._preview_required is True
    assert v.place_tokens() == 2
    v._place("aec-x", "YES", D("0.45"), D("2"), "rn1_open")
    assert [p for _m, p in v.t.calls][-2:] == ["/v1/order/preview",
                                               "/v1/orders"]


def test_skip_preview_with_an_expiry_needs_the_record_to_show_it(
        monkeypatch, lane):
    gt = "2027-01-01T00:00:00Z"
    want = MX._body("aec-x", "YES", D("0.45"), D("2"), True, gt)["tif"]
    for row, ok in (({"marketSlug": "aec-x", "tif": want}, True),
                    ({"marketSlug": "aec-x",
                      "tif": "TIME_IN_FORCE_GOOD_TILL_CANCEL"}, False),
                    ({"marketSlug": "aec-x"}, False)):    # not shown: no
        v, cancelled = _venue(monkeypatch, lane, row, gt=gt)
        if ok:
            v._place("aec-x", "YES", D("0.45"), D("2"), "rn1_open")
            assert v._no_preview_ok == {"gtd"} and cancelled == []
        else:
            with pytest.raises(MX.Halt):
                v._place("aec-x", "YES", D("0.45"), D("2"), "rn1_open")
            assert cancelled == ["N1"] and v._preview_required


def test_skip_preview_unreadable_readback_fails_closed(monkeypatch, lane):
    v, cancelled = _venue(monkeypatch, lane, None)

    def boom(t, oid):
        raise TimeoutError()
    v.q1 = SimpleNamespace(_order_status=boom, RejectedNoFill=KeyError)
    with pytest.raises(MX.Halt):
        v._place("aec-x", "YES", D("0.45"), D("2"), "rn1_open")
    assert cancelled == ["N1"] and v._preview_required


def test_skip_preview_never_applies_to_a_non_post_only_order(monkeypatch,
                                                              lane):
    v, _c = _venue(monkeypatch, lane, {"marketSlug": "aec-x"})
    monkeypatch.setattr(lane, "outcome_bbo",
                        lambda t, slug, side: {"bid": D("0.44"),
                                               "ask": D("0.45")})
    v._place("aec-x", "YES", D("0.45"), D("2"), "x", post_only=False)
    assert [p for _m, p in v.t.calls] == ["/v1/order/preview", "/v1/orders"]
