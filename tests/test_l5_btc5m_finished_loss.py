"""FINISHED-WINDOW WORST CASE (L5_BTC5M_FINISHED_WINDOW_WORST_CASE, default OFF). OFFLINE.

The finished window is the live 2026-12-22 04:25Z one (its real fills): $0.5976 gross, worst case a gain of
$0.0224. It blocked every 04:30Z opening against the $0.70 room until it settled. Synthetic ids."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_finished_loss as FL
from src import l5_btc5m_runner as RUN
from src import l5_shared_reservation as RESV

OLD, NEW = "cpc-btc-updown-5m-2026-12-22-0425z", "cpc-btc-updown-5m-2026-12-22-0430z"
P = X.COID_PREFIX
FILLS = [("DOWN", ".5", ".34"), ("UP", ".5", ".59"), ("DOWN", ".07", ".24"), ("UP", ".07", ".68"),
         ("DOWN", ".05", ".22"), ("UP", ".05", ".73"), ("UP", ".09", ".14"), ("UP", ".09", ".09")]
OPENING = [("UP", D(".5"), D(".48")), ("DOWN", D(".5"), D(".49"))]
T0 = dt.datetime(2026, 12, 22, 4, 30, 5, tzinfo=dt.timezone.utc)


class Venue:
    def __init__(self, ex):
        self.reads, self.fail = 0, None
        self.orders = {}
        for r in ex._ledger["orders"].values():
            own = D(r["price"])
            self.orders[r["venue_order_id"]] = {
                "id": r["venue_order_id"], "marketSlug": r["market"], "state": "ORDER_STATE_FILLED",
                "cumQuantity": r["filled_qty"], "leavesQuantity": "0",
                "outcomeSide": "OUTCOME_SIDE_YES" if r["side"] == "UP" else "OUTCOME_SIDE_NO",
                "side": "ORDER_SIDE_BUY" if r["side"] == "UP" else "ORDER_SIDE_SELL",
                "intent": "ORDER_INTENT_BUY_LONG" if r["side"] == "UP" else "ORDER_INTENT_BUY_SHORT",
                "action": "ORDER_ACTION_BUY", "quantity": float(r["qty"]),
                "price": {"value": str(own if r["side"] == "UP" else 1 - own), "currency": "USD"},
                "avgPx": str(own if r["side"] == "UP" else 1 - own), "commissionNotionalTotalCollected": "0"}
        self.page = {}
        self.open, self.pos = [], [{"marketSlug": OLD, "qtyBoughtDecimal": "0.80", "qtySoldDecimal": "0.62"}]

    def order(self, vid):
        self.reads += 1
        if self.fail:
            raise self.fail
        return self.orders[vid]

    def open_orders_body(self):
        return {"orders": self.open}

    def positions_body(self):
        return dict({"positions": self.pos, "availablePositions": [], "nextCursor": "", "eof": True}, **self.page)


class Ex:
    """The real reservation / loss methods of the executor over a small ledger."""
    for _n in ("inventory", "pending_settlement", "pending_worst_case_usd", "sync_reservation", "_resv_split_terms",
               "_scaled_loss_fault", "_reservation_cap", "market_worst_loss", "finished_loss_record",
               "prove_finished_loss", "_finished_loss"):
        locals()[_n] = getattr(X.Btc5mExecutor, _n)
    _resv_fee = staticmethod(X.Btc5mExecutor._resv_fee)
    _step_loss_room, _ledger_ok, halted_reason = D("6"), True, None

    def __init__(self, fills=FILLS):
        self.now, orders = T0, {}
        inv = {s: {"qty": D(0), "cost": D(0)} for s in ("UP", "DOWN")}
        for i, (s, q, p) in enumerate(fills):
            orders[P + "o%d" % i] = {"market": OLD, "venue_order_id": "v%d" % i, "side": s, "state": "FILLED",
                                     "qty": q, "price": p, "filled_qty": q, "filled_cost": str(D(q) * D(p)),
                                     "venue_fees": "0", "post_only": True}
            inv[s]["qty"] += D(q)
            inv[s]["cost"] += D(q) * D(p)
        self._ledger = {"settled": {}, "orders": orders,
                        "inventory": {OLD: {s: {k: str(v) for k, v in d.items()} for s, d in inv.items()}}}

    def _now(self):
        return self.now

    def size_scaled(self):
        return True

    def _resting(self, m, now):
        return []

    def day_settled_pnl(self, now):
        return D(0)

    def settled_history(self):
        return []

    def live_orders(self):
        return {}

    def prove(self, v, closed=True, close_verified=False):
        return self.prove_finished_loss(OLD, closed=closed, read_order=v.order, open_orders_body=v.open_orders_body(),
                                        positions_body=v.positions_body(), close_verified=close_verified)

    def judge(self, legs=OPENING):
        """(refusal, exposure) of the opening set exactly as the pre-check and `_place` judge it."""
        exp = {}
        cap, why = self._reservation_cap(NEW, self.now, exp)
        assert why is None and cap == D("2")
        return self._scaled_loss_fault(NEW, legs, self.now, exp), exp


@pytest.fixture
def ex(tmp_path, monkeypatch):
    monkeypatch.setenv(RESV.PATH_ENV, str(tmp_path / "r.json"))
    monkeypatch.setenv(X.RESV_GROSS_LOSS_SPLIT_ENV, "ON")
    monkeypatch.setenv(FL.ENV, "ON")
    monkeypatch.setattr(RESV, "aggregate_ceiling", lambda: D("2"))
    monkeypatch.setattr(X.PMODE, "envelope", lambda now=None: {"ok": True, "scope": {
        "max_aggregate_usd": D("2"), "max_daily_loss_usd": D("4")}})
    monkeypatch.setattr(X, "campaign_loss_verdict", lambda d, h, n: {"ok": True, "room_usd": "0.70"})
    monkeypatch.setattr(X, "size_scaled_stage", lambda: True)
    e = Ex()
    for k, r in e._ledger["orders"].items():
        assert RESV.reserve(lane=X.STRATEGY, key=k, usd=r["filled_cost"], now="t", cap_usd=D("2"))["ok"]
    return e


LOSS = "CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM"


def test_off_reproduces_the_live_refusal_even_with_a_proof(ex, monkeypatch):
    v = Venue(ex)
    assert ex.prove(v)["ok"]
    monkeypatch.setenv(FL.ENV, "on")                                       # only exactly ON
    why, exp = ex.judge()
    assert why[0] == LOSS and why[1]["other_holds_usd"] == "0.5976"
    assert why[1]["budget_usd"] == "0.70" and "other_holds_loss_usd" not in exp


def test_a_proven_window_is_charged_its_worst_case_and_the_opening_fits(ex):
    rec = ex.prove(Venue(ex))
    assert rec["ok"] and rec["gross_usd"] == D("0.5976") and rec["worst_loss_usd"] == 0      # a gain is no credit
    why, exp = ex.judge()
    assert why is None and exp["other_holds_gross_usd"] == "0.5976" and D(exp["other_holds_loss_usd"]) == 0
    #: and under the lock, where the gross check still counts every dollar held
    w, t = ex._resv_split_terms(NEW, "UP", D(".5"), D(".48"), True, ex.now, exp)
    assert w is None and t["kw"]["loss_cap_usd"] == D("0.70")
    r = RESV.reserve(lane=X.STRATEGY, key="n1", usd=t["usd"], now="t", cap_usd=D("2"), **t["kw"])
    assert r["ok"] and r["aggregate_usd"] == "0.8376"


def test_the_070_limit_still_binds(ex):
    assert ex.prove(Venue(ex))["ok"]
    assert ex.judge([("UP", D("1"), D(".70"))])[0] is None
    assert ex.judge([("UP", D("1"), D(".71"))])[0][0] == LOSS


def test_the_gross_cap_still_counts_the_finished_window_in_full(ex):
    ex.prove(Venue(ex))
    fin = ex._finished_loss(NEW)
    kw = dict(lane=X.STRATEGY, now="t", cap_usd=D("2"), loss_usd=D("0"), loss_cap_usd=D(".7"), loss_finished=fin)
    assert RESV.reserve(key="a", usd="1.41", **kw)["reason"] == "RESERVATION_WOULD_EXCEED_CAP"
    assert RESV.reserve(key="a", usd="1.40", **kw)["ok"]


def test_a_residual_loss_with_fees_is_charged_and_never_less_than_before(ex, monkeypatch, tmp_path):
    monkeypatch.setenv(RESV.PATH_ENV, str(tmp_path / "r2.json"))
    e = Ex([("UP", ".5", ".60"), ("DOWN", ".3", ".38")])
    down = e._ledger["orders"][P + "o1"]
    down.update(post_only=False, venue_fees="0.02")
    for k, r in e._ledger["orders"].items():
        RESV.reserve(lane=X.STRATEGY, key=k, usd="0.5", now="t", cap_usd=D("2"))
    e.sync_reservation()
    v = Venue(e)
    v.pos = [{"marketSlug": OLD, "qtyBoughtDecimal": "0.5", "qtySoldDecimal": "0.3"}]
    v.orders["v1"]["commissionNotionalTotalCollected"] = "0.02"
    rec = e.prove(v)
    #: 0.30 + 0.114 + fee 0.02 - 0.3 matched
    assert rec["ok"] and rec["worst_loss_usd"] == D("0.134")
    _, exp = e.judge()
    assert D(exp["other_holds_loss_usd"]) == D("0.134")
    #: the unsettled worst case comes off the room too, with the 0.02 commission its crossing fill paid
    assert D(exp["scaled_campaign_loss_budget_usd"]) == D("0.70") - D("0.134")




BAD = {}
for _name, _f in {
    "ORDER_NOT_TERMINAL": lambda e, v: v.orders["v3"].update(state="ORDER_STATE_PARTIALLY_FILLED"),
    "ORDER_NOT_TERMINAL ": lambda e, v: v.orders["v3"].update(leavesQuantity="0.01"),
    "ORDER_FILL_DISAGREES": lambda e, v: v.orders["v3"].update(cumQuantity="0.08"),
    "ORDER_FILL_UNREADABLE": lambda e, v: v.orders["v3"].pop("cumQuantity"),
    "ORDER_COST_DISAGREES": lambda e, v: v.orders["v3"].update(avgPx="0.69"),
    "ORDER_COST_UNREADABLE": lambda e, v: v.orders["v3"].pop("avgPx"),
    "ORDER_FEE_UNREADABLE": lambda e, v: v.orders["v3"].pop("commissionNotionalTotalCollected"),
    "ORDER_FEE_UNREADABLE ": lambda e, v: v.orders["v3"].update(commissionNotionalTotalCollected="-0.01"),
    "ORDER_RECORD_UNREADABLE": lambda e, v: v.orders.update(v3=None),
    "ORDER_RECORD_FOREIGN": lambda e, v: v.orders["v3"].update(id="zz"),
    "ORDER_RECORD_FOREIGN ": lambda e, v: v.orders["v3"].update(marketSlug=NEW),
    "ORDER_ID_UNKNOWN": lambda e, v: e._ledger["orders"][P + "o3"].update(venue_order_id=None),
    "ORDER_STILL_OPEN_IN_LEDGER": lambda e, v: e._ledger["orders"][P + "o3"].update(state=X.UNCERTAIN),
    "FILLS_DO_NOT_EQUAL_LEGS": lambda e, v: (e._ledger["orders"].pop(P + "o3")),
    "OPEN_ORDER_IN_MARKET": lambda e, v: v.open.append({"marketSlug": OLD}),
    "OPEN_ORDERS_INCOMPLETE ": lambda e, v: v.open.append({}),
    "OPEN_ORDERS_INCOMPLETE": lambda e, v: setattr(v, "open", None),
    "POSITIONS_INCOMPLETE": lambda e, v: setattr(v, "pos", None),
    "POSITION_DISAGREES": lambda e, v: v.pos[0].update(qtySoldDecimal="0.61"),
    "SEVERAL_POSITION_ROWS": lambda e, v: v.pos.append(dict(v.pos[0])),
    "RESIDUAL_WITHOUT_POSITION_ROW": lambda e, v: v.pos.clear(),
    "ORDER_ID_REPEATED": lambda e, v: e._ledger["orders"][P + "o3"].update(venue_order_id="v2"),
    "ORDER_ID_REPEATED ": lambda e, v: e._ledger["orders"][P + "o3"].update(venue_order_id=" V2"),
    "ORDER_IDENTITY_UNSTATED": lambda e, v: v.orders["v3"].pop("id"),
    "ORDER_IDENTITY_UNSTATED ": lambda e, v: v.orders["v3"].pop("marketSlug"),
    "ORDER_IDENTITY_UNSTATED  ": lambda e, v: v.orders["v3"].update(orderId="zz"),
    "ORDER_SIDE_UNPROVEN": lambda e, v: v.orders["v3"].pop("intent"),
    "ORDER_SIDE_UNPROVEN ": lambda e, v: v.orders["v3"].pop("outcomeSide"),
    "ORDER_SIDE_UNPROVEN  ": lambda e, v: v.orders["v3"].pop("side"),
    "ORDER_SIDE_UNPROVEN   ": lambda e, v: v.orders["v3"].update(intent="ORDER_INTENT_BUY_SHORT"),
    "ORDER_SIDE_UNPROVEN    ": lambda e, v: v.orders["v3"].update(intent="ORDER_INTENT_SELL_LONG",
                                                                      side="ORDER_SIDE_SELL"),
    "ORDER_SIDE_UNPROVEN     ": lambda e, v: v.orders["v3"].update(action="ORDER_ACTION_SELL"),
    "ORDER_SIDE_DISAGREES": lambda e, v: v.orders["v3"].update(
        outcomeSide="OUTCOME_SIDE_NO", side="ORDER_SIDE_SELL", intent="ORDER_INTENT_BUY_SHORT"),
    "ORDER_TERMS_DISAGREE": lambda e, v: v.orders["v3"].update(quantity=0.08),
    "ORDER_TERMS_DISAGREE ": lambda e, v: v.orders["v3"].pop("quantity"),
    "ORDER_TERMS_DISAGREE  ": lambda e, v: v.orders["v3"].update(price={"value": "0.67"}),
    "ORDER_TERMS_DISAGREE   ": lambda e, v: v.orders["v3"].pop("price"),
    "ORDER_NOT_TERMINAL  ": lambda e, v: v.orders["v3"].pop("leavesQuantity"),
    "POSITIONS_INCOMPLETE ": lambda e, v: v.page.update(eof=False),
    "POSITIONS_INCOMPLETE  ": lambda e, v: v.page.update(eof=None),
    "POSITIONS_INCOMPLETE   ": lambda e, v: v.page.update(nextCursor="abc"),
    "POSITIONS_INCOMPLETE    ": lambda e, v: v.pos.append({"qtyBoughtDecimal": "1"}),
    "POSITIONS_INCOMPLETE     ": lambda e, v: v.pos.append("x"),
    "POSITIONS_INCOMPLETE      ": lambda e, v: setattr(v, "pos", {OLD: None}),
    "POSITIONS_INCOMPLETE       ": lambda e, v: setattr(v, "pos", {OLD: {"marketSlug": NEW}}),
    "PROOF_READ_FAILED:TimeoutError": lambda e, v: setattr(v, "fail", TimeoutError()),
}.items():
    BAD[_name] = _f


@pytest.mark.parametrize("name", sorted(BAD))
def test_any_incomplete_evidence_stays_at_gross(ex, name):
    v = Venue(ex)
    BAD[name](ex, v)
    rec = ex.prove(v)
    assert not rec["ok"] and rec["reason"] == name.strip()
    assert ex._finished_loss(NEW) == [] and ex.judge()[0][0] == LOSS


def test_not_closed_and_unreadable_ledger_refuse(ex):
    v = Venue(ex)
    assert ex.prove(v, closed=False)["reason"] == "WINDOW_NOT_CLOSED"
    ex._ledger_ok = False
    assert ex.prove(v)["reason"] == "LEDGER_UNREADABLE"


def test_a_residual_verified_at_close_needs_no_later_row(ex):
    v = Venue(ex)
    v.pos = []
    assert ex.prove(v, close_verified=True)["holdings_source"] == "VENUE_POSITION_ROW_AT_CLOSE"


def test_a_proof_is_withdrawn_by_age_change_and_a_later_failure(ex):
    v = Venue(ex)
    assert ex.prove(v)["ok"] and ex._finished_loss(NEW)
    ex.now = T0 + dt.timedelta(seconds=301)
    assert ex._finished_loss(NEW) == []
    ex.now = T0
    assert ex._finished_loss(NEW)
    ex._ledger["orders"][P + "o0"]["venue_fees"] = "0.01"                   # any ledger fact
    assert ex._finished_loss(NEW) == []
    ex._ledger["orders"][P + "o0"]["venue_fees"] = "0"
    assert ex._finished_loss(NEW)
    v.fail = OSError()
    assert not ex.prove(v)["ok"] and ex._finished_loss(NEW) == []


@pytest.mark.parametrize("tamper", ["bigger", "missing", "lane", "unreadable"])
def test_holds_the_proof_does_not_cover_stay_at_gross(ex, tamper):
    ex.prove(Venue(ex))
    fin, k = ex._finished_loss(NEW), P + "o0"
    holds = RESV.snapshot()["holds"]
    holds = {a: dict(b) for a, b in holds.items()}
    gross = sum(D(str(h["usd"])) for h in holds.values())
    assert RESV.loss_charge(holds, lane=X.STRATEGY, own=(), finished=fin) == 0
    want = gross
    if tamper == "bigger":
        holds[k]["usd"], want = "0.18", gross + D("0.01")
    elif tamper == "missing":
        want -= D(str(holds.pop(k)["usd"]))
    elif tamper == "lane":
        holds[k]["lane"] = "other"
    else:
        holds[k]["usd"], want = "x", None
    assert RESV.loss_charge(holds, lane=X.STRATEGY, own=(), finished=fin) == want


def test_another_lanes_hold_is_still_charged_at_gross(ex):
    ex.prove(Venue(ex))
    assert RESV.reserve(lane="sports", key="s", usd="0.46", now="t", cap_usd=D("2"))["ok"]
    why, exp = ex.judge()                                                  # .245 + .46 > .70
    assert why[0] == LOSS and exp["other_holds_loss_usd"] == "0.46"


def test_outside_the_gross_loss_split_nothing_changes(ex, monkeypatch):
    ex.prove(Venue(ex))
    monkeypatch.delenv(X.RESV_GROSS_LOSS_SPLIT_ENV)
    assert ex._finished_loss(NEW) == []


# ------------------------------------------- one venue fill must never count twice (owner review of d29090405, #251)
def two_rows(monkeypatch, tmp_path, name):
    monkeypatch.setenv(RESV.PATH_ENV, str(tmp_path / name))
    e = Ex([("UP", ".5", ".50"), ("DOWN", ".5", ".50")])
    for k in e._ledger["orders"]:
        assert RESV.reserve(lane=X.STRATEGY, key=k, usd="0.25", now="t", cap_usd=D("2"))["ok"]
    return e


def test_the_reviewers_counterexample_one_fill_on_both_sides_stays_at_gross(ex, monkeypatch, tmp_path):
    """Opposite rows naming ONE terminal order, 0.50 at 0.50, no position row, no close verification. At .50 the
    price reads the same from both sides, so only identity and side can tell. On d29090405 this proved zero loss."""
    e = two_rows(monkeypatch, tmp_path, "one.json")
    v = Venue(e)
    v.pos = []
    e._ledger["orders"][P + "o1"]["venue_order_id"] = "v0"
    assert e.prove(v)["reason"] == "ORDER_ID_REPEATED" and v.reads == 1
    assert e._finished_loss(NEW) == [] and e.judge()[0][0] == LOSS


def test_two_ids_served_the_same_fill_are_caught_by_the_stated_id_and_side(ex, monkeypatch, tmp_path):
    e = two_rows(monkeypatch, tmp_path, "two.json")
    v = Venue(e)
    v.pos, v.orders["v1"] = [], dict(v.orders["v0"])
    assert e.prove(v)["reason"] == "ORDER_RECORD_FOREIGN"
    v.orders["v1"]["id"] = "v1"
    assert e.prove(v)["reason"] == "ORDER_SIDE_DISAGREES"


def test_two_distinct_fills_with_a_complete_empty_position_list_are_proven(ex, monkeypatch, tmp_path):
    e = two_rows(monkeypatch, tmp_path, "ok.json")
    v = Venue(e)
    v.pos = {}                                                             # the shape the venue served 2026-09-25
    rec = e.prove(v)
    assert rec["ok"] and rec["holdings_source"] == "MATCHED_NO_ROW" and rec["worst_loss_usd"] == 0
    v.page = {"eof": False}
    assert e.prove(v)["reason"] == "POSITIONS_INCOMPLETE" and e._finished_loss(NEW) == []
    v.page, v.pos = {}, {OLD: {"qtyBoughtDecimal": "0.5", "qtySoldDecimal": "0"}}      # what one fill would leave
    assert e.prove(v)["reason"] == "POSITION_DISAGREES"


@pytest.mark.parametrize("body", [None, [], "x", {}, {"error": "x"}, {"orders": None}, {"orders": [None]},
                                  {"orders": [], "openOrders": []}, {"orders": [], "nextCursor": "c"},
                                  {"orders": [], "eof": False}])
def test_an_unrecognised_open_order_response_is_not_an_empty_one(ex, body):
    v = Venue(ex)
    v.open_orders_body = lambda: body
    assert ex.prove(v)["reason"] == "OPEN_ORDERS_INCOMPLETE"


def test_the_real_transport_hands_over_the_raw_bodies():
    from src import l5_pmus_transport as T
    t = T.PmusTransport.__new__(T.PmusTransport)
    t._get = lambda path: {"path": path, "eof": True}
    assert t.positions_body() == {"path": "/v1/portfolio/positions", "eof": True}
    assert t.open_orders_body() == {"path": "/v1/orders/open", "eof": True}


# ---------------------------------------------------------------- the runner's reads
def session(ex, v, now=None):
    s = RUN.Session.__new__(RUN.Session)
    s.market, s.ex, s.t, s.logs = NEW, ex, v, []
    s._log = lambda k, d: s.logs.append((k, d))
    return s


def test_runner_proves_once_and_logs_no_order_id(ex):
    v = Venue(ex)
    s, now = session(ex, v), T0.timestamp()
    s.prove_finished_windows(now)
    assert v.reads == 8 and ex._finished_loss(NEW)
    s.prove_finished_windows(now + 60)
    assert v.reads == 8 and len(s.logs) == 1
    assert s.logs[0][1]["ok"] and "v3" not in str(s.logs) and P not in str(s.logs)


def test_runner_retries_a_failed_proof_at_a_bounded_rate_and_never_raises(ex):
    v = Venue(ex)
    v.fail = TimeoutError()
    s, now = session(ex, v), T0.timestamp()
    for i in range(10):
        s.prove_finished_windows(now + i)
    assert v.reads == 2 and ex.judge()[0][0] == LOSS
    v.fail = None
    s.prove_finished_windows(now + 11)
    assert ex.judge()[0] is None
    ex.pending_settlement = lambda: 1 / 0
    s.prove_finished_windows(now + 400)
    assert s.logs[-1][1]["reason"] == "READ_FAILED"


def test_runner_waits_longer_while_this_window_has_a_working_order(ex):
    v = Venue(ex)
    v.fail = TimeoutError()
    ex.live_orders = lambda: {"x": {"market": NEW}}
    s, now = session(ex, v), T0.timestamp()
    for i in range(0, 30, 5):
        s.prove_finished_windows(now + i)
    assert v.reads == 1


def test_runner_off_reads_nothing_and_a_running_window_is_not_finished(ex, monkeypatch):
    v = Venue(ex)
    s = session(ex, v)
    s.prove_finished_windows(T0.timestamp() - 30)
    assert v.reads == 0 and s.logs[0][1]["reason"] == "WINDOW_NOT_CLOSED"
    monkeypatch.delenv(FL.ENV)
    s.prove_finished_windows(T0.timestamp())
    assert v.reads == 0 and len(s.logs) == 1
