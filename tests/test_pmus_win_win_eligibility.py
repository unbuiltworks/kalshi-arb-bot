"""Exercise the reward-led RN1 path with a fake venue and no live credentials."""
from decimal import Decimal as D

import pytest

from src import pmus_batch_orders as BO
from src import pmus_reward_led as RL
from src import pmus_sports_two_sided as M
from tests.test_pmus_reward_led import (
    NBA, TT, check_limits, intl_quote, opened, rt, run_cycle, setup_markets,
)


@pytest.fixture
def held(rt):
    e, v = rt["e"], rt["v"]
    setup_markets(v)
    run_cycle(e, v)
    assert {o["side"] for o in opened(v, TT)} == {"YES", "NO"}
    return e, v, e.rl_disc()


def test_withdrawal_ends_resting_adds_without_touching_other_market(held):
    e, v, d = held
    prior = opened(v, NBA)
    assert prior and e.b.m(TT)["reward_led"]
    d.prog[TT] = None
    before = v.n
    e.step_market(TT)
    assert not opened(v, TT)
    assert opened(v, NBA) == prior and v.n == before
    assert not e.reserved_orders(TT)
    check_limits(e, v)


def test_a_withdrawn_program_cannot_replenish_after_partial_fill(held):
    e, v, d = held
    yes = next(o for o in opened(v, TT) if o["side"] == "YES")
    yes["filled"] = D("2")
    d.prog[TT] = None
    e.step_market(TT)
    mk = e.b.m(TT)
    assert D(mk["pos"]["YES"]) == 2 and D(mk["cost"]["YES"]) == 2 * yes["px"]
    assert not any(o["open"] and not M.is_completion_stage(o["stage"])
                   for o in mk["orders"].values())
    assert all(o["side"] == "NO" and o["qty"] <= 2 for o in opened(v, TT))
    check_limits(e, v)


@pytest.mark.parametrize("age", [901, -1, float("nan"), float("inf")])
def test_discovery_age_cannot_justify_new_risk(held, age):
    e, v, d = held
    d.seen[TT] = d.clock() - age
    n = e._rget.n
    assert e.final_gate(TT, "YES", ".40", "1", "rn1_open") == "reward_led_period_unverified"
    assert e._rget.n == n


@pytest.mark.parametrize("changes", [
    {"status": "inactive"}, {"status": None}, {"programId": "replacement"},
    {"start": "not-a-date"}, {"end": "bad"}, {"end": "2026-11-20T00:00:00Z"},
    {"pool": 0}, {"pool": float("nan")}, {"target": 0}, {"df": 1.2},
    {"unknown_terms": ["minimumVolume"]},
])
def test_invalid_period_cannot_open_even_when_the_book_tag_survives(held, changes):
    e, v, d = held
    d.prog[TT]["periods"][0].update(changes)
    assert e.final_gate(TT, "YES", ".40", "1", "rn1_open") == "reward_led_period_unverified"


def test_true_reduction_survives_but_reserved_quantity_cannot_be_reused(held):
    e, v, d = held
    for oid, o in e.b.m(TT)["orders"].items():
        o["open"] = False
        v.cancel(oid)
    mk = e.b.m(TT)
    mk["pos"]["YES"], mk["cost"]["YES"] = "2", ".88"
    d.prog[TT] = None
    args = (TT, "NO", D(".48"), D("2"), "two_sided_complete")
    assert e.final_gate(*args) is None
    e.reserve_order(*args)
    assert e.final_gate(*args) == "reward_led_period_unverified"


def test_score_reused_only_for_same_period_terms_and_live_phase(held, monkeypatch):
    e, v, d = held
    monkeypatch.setattr(RL, "SCORE_TTL_S", 60)
    p = e.b.m(TT)["reward"]
    sc = e.rl_score(TT, p)
    n = e._rget.n
    assert e.rl_score(TT, dict(p)) == sc and e._rget.n == n
    reduced = dict(p, pool_rate_usd_s=p["pool_rate_usd_s"] / 10)
    assert e.rl_score(TT, reduced)["score"] == pytest.approx(sc["score"] / 10)
    assert e._rget.n == n + 1
    monkeypatch.setattr(e, "event_live", lambda s: False)
    assert e.rl_score(TT, reduced)["why"] == "pregame_estimate_skipped"


def test_fair_moves_against_one_side_only(held):
    e, v, d = held
    intl_quote(v.guard, "tok-tt", "0.40", "0.41")
    before = v.n
    e.step_market(TT)
    assert {o["side"] for o in opened(v, TT)} == {"NO"}
    assert v.n == before


def test_period_lost_during_durable_reservation_prevents_send(held, monkeypatch):
    e, v, d = held
    before = v.n
    save = e.b.save
    def expire():
        save()
        d.prog[TT] = None
    monkeypatch.setattr(e.b, "save", expire)
    monkeypatch.setattr(M, "RESERVATION_WAL", True)
    e.place(TT, "YES", D(".40"), D("1"), "rn1_open")
    assert d.prog[TT] is None
    assert v.n == before and not e.reserved_orders(TT)


def test_queued_add_is_rechecked_before_batch_post(held, monkeypatch):
    e, v, d = held
    monkeypatch.setattr(BO, "ON", True)
    BO.begin(e)
    e.place(TT, "YES", D(".40"), D("1"), "rn1_open")
    assert e.reserved_orders(TT)
    d.prog[TT] = None
    assert BO.flush(e, M.log) == 0
    assert not e.reserved_orders(TT)


def test_newer_active_market_read_can_veto_slate_cache(held):
    e, v, d = held
    assert d.prog[TT]
    v.programs.clear()
    e._prog.clear()
    e.refresh_active_rewards()
    assert not e._prog[TT][1]
    assert e.final_gate(TT, "YES", ".40", "1", "rn1_open") == "reward_led_period_unverified"


def test_withdrawal_pulls_quotes_when_book_has_disappeared(held, monkeypatch):
    e, v, d = held
    d.prog[TT] = None
    monkeypatch.setattr(v, "bbo", lambda slug: None)
    e.step_market(TT)
    assert not opened(v, TT)
    assert opened(v, NBA)


def test_pending_reservation_prevents_flat_release(held, monkeypatch):
    e, v, d = held
    rid = e.reserve_order(TT, "YES", ".40", "1", "rn1_open")
    monkeypatch.setattr(RL, "ROTATE_S", 0.0)
    d.prog[TT] = None
    e._rl_cycle(v.account(), v.targets)
    assert e.rl_is(TT) and TT in e.active()
    assert rid in e._reservations()
    assert not opened(v, TT)


@pytest.mark.parametrize("event", ["end", "fair", "timeout", "ok"])
def test_real_preview_and_last_order_check(held, event, monkeypatch):
    from src import pmus_micro_executor as micro
    e, v, d = held
    calls = []
    class Transport:
        def request(self, method, path, body=None, **kw):
            calls.append(path)
            if path.endswith("/preview"):
                if event == "end":
                    d.prog[TT] = None
                if event == "fair":
                    intl_quote(v.guard, "tok-tt", ".30", ".31")
                return {"order": {"marketSlug": TT}}
            if path.endswith("/bbo"):
                return {"marketData": {"bestBid": ".45", "bestAsk": ".47"}}
            assert path == "/v1/orders"
            if event == "timeout":
                raise TimeoutError("unknown")
            return {"id": "confirmed"}
    real = M.Venue.__new__(M.Venue)
    real.__dict__.update(vars(v))
    real.t, real.micro = Transport(), micro
    real.spec, real.bbo, real.top_depth = v.spec, v.bbo, v.top_depth
    e.v = real
    monkeypatch.setattr(M, "SKIP_PREVIEW", False)
    monkeypatch.setattr(micro.q1, "persist_intent", lambda record: None)
    monkeypatch.setattr(micro.q1, "ledger_append", lambda record: None)
    args = (TT, "YES", D(".40"), D("1"), "rn1_open")
    if event == "timeout":
        with pytest.raises(TimeoutError):
            e.place(*args)
        assert len(e.reserved_orders(TT)) == 1
        assert calls.count("/v1/orders") == 1
    else:
        e.place(*args)
        assert not e.reserved_orders(TT)
        assert ("confirmed" in e.b.m(TT)["orders"]) == (event == "ok")
        assert calls.count("/v1/orders") == int(event == "ok")
    assert calls[:2] == ["/v1/order/preview", f"/v1/markets/{TT}/bbo"]
    assert real.last_order_post.attempted == (event in ("ok", "timeout"))


def test_batch_revocation_keeps_other_child_and_correct_ack(held, monkeypatch):
    from tests.test_pmus_batch_orders import T, Rejected, _record
    from types import SimpleNamespace
    e, v, d = held
    monkeypatch.setattr(BO, "ON", True)
    v.t = T(v)
    v.q1 = SimpleNamespace(_order_status=lambda t, oid: _record(v, oid),
                           RejectedNoFill=Rejected)
    BO.begin(e)
    for slug in (TT, NBA):
        e.place(slug, "YES", D(".40"), D("1"), "rn1_open")
    assert len(e._batch_q) == 2
    d.prog[TT] = None
    assert BO.flush(e, M.log) == 1
    assert not e.reserved_orders()
    assert "b1" in e.b.m(NBA)["orders"] and "b1" not in e.b.m(TT)["orders"]
    assert [o["marketSlug"] for o in v.t.calls[0][2]["orders"]] == [NBA]


def test_asymmetric_position_both_payoffs_follow_cumulative_fill_value(held):
    """Synthetic fill reports only. The two outcomes must use the same cash cost."""
    from src import pmus_pilot_pnl as pilot, pmus_sports_pnl as pnl
    e, v, d = held
    mk = e.b.m(TT)
    oid = {o["side"]: k for k, o in mk["orders"].items()}
    # Two fills at .40, then three more for a cumulative average of .42.
    y, n = v.orders[oid["YES"]], v.orders[oid["NO"]]
    y.update(filled=D("2"), px=D(".40"))
    e._record_fill(TT, "YES", oid["YES"], v.status(oid["YES"]))
    assert pilot.book_worst_case({TT: mk}) == D("-.80")
    y.update(filled=D("5"), px=D(".42"), open=False)
    n.update(filled=D("4.9"), px=D(".52"))
    d.prog[TT] = None
    e.step_market(TT)
    assert not opened(v, TT)
    assert D(mk["cost"]["YES"]) == D("2.10")
    assert D(mk["cost"]["NO"]) == D("2.548")
    assert pilot.book_worst_case({TT: mk}) == D(".252")
    assert pnl.book_settled({TT: mk})["markets"] == 0
    for price, gross in [("1", ".352"), ("0", ".252")]:
        result = pnl.book_settled({TT: dict(mk, settle_px=price)})
        assert result["settled_usd"] == D(gross)
