"""Inventory-aware same-side accumulation (owner #251 7541577569).

Default off and bit-identical; on only in the ACCUMULATION windows of an
alternating campaign document. Maker-only; taker evaluated and logged only.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys
from decimal import Decimal as D

import pytest

from src import l5_behaviour_probe as PROBE
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from tests import fixtures_btc5m_accum_golden_gen as G
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    MARKET, Rig, armed, clean_env, place, scripted)
from tests.test_l5_btc5m_submit_evidence import OUTCOMES, _ev
from tests.test_l5_btc5m_execution import CA, AUTH

UTC = dt.timezone.utc
ON = {"mode": "ALTERNATE", "arm": "ACCUMULATION", "on": True}
P = C.Params(**G.STRADDLE)
BOOK = {"bid": "0.60", "ask": "0.62", "age_s": 0.1}
UP8 = {"UP": {"qty": "0.08", "cost": "0.048"}}

#: sha256 of `fixtures_btc5m_accum_golden_gen.run()` (canonical JSON plus a
#: newline) computed against 2c252665, the pre-accumulation lane
GOLDEN_2C252665 = \
    "23f24aa5b1a5cd99202c882b5c2c2b41d81c9c16b35151870efc089eb6d95d49"


@pytest.fixture(autouse=True)
def _ctrl_on(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.delenv(C.WINWIN_ENV, raising=False)
    monkeypatch.delenv(PROBE.ACCUMULATION_ENV, raising=False)
    yield


def acc(inv=UP8, rest=(), book=BOOK, p="0.80", age=1.0, t=60.0, room="0.50",
        params=P, orders=()):
    res = {"action": C.HOLD_OR_SKIP, "why": "CORE", "orders": list(orders),
           "evaluation": {}}
    return C.accumulate(res, book=book, t_in_window_s=t, inventory=inv if isinstance(inv, str) else dict(inv),
                        resting=list(rest), params=params, p_up=p,
                        p_age_s=age, loss_room_usd=room)


def places(r):
    return [o for o in r["orders"] if o["op"] == "PLACE"]


def cancels(r):
    return [o for o in r["orders"] if o["op"] == "CANCEL"]


def why(r):
    return r["evaluation"]["accumulation"]["why"]


# ------------------------------------------------------------- economics

def test_marginal_ev_is_terminal_payoff_less_price_and_haircut():
    cfg = C.AccumConfig()
    e = C.accumulation_economics(side=C.UP, price=D("0.60"), p_up=D("0.80"),
                                 cfg=cfg)
    # q 0.80, shape (1 + 4*.8*.2)/2 = 0.82, haircut 0.0328
    assert e["haircut"] == D("0.04") * D("0.82")
    assert e["ev_per_ct"] == D("0.80") - D("0.0328") - D("0.60")
    d = C.accumulation_economics(side=C.DOWN, price=D("0.38"),
                                 p_up=D("0.80"), cfg=cfg)
    assert d["q"] == D("0.20") and d["ev_per_ct"] < 0


def test_negative_marginal_ev_gives_no_action():
    r = acc(p="0.62")       # UP fill-conditional q < 0.61
    assert places(r) == [] and cancels(r) == []
    assert r["evaluation"]["accumulation"]["action"] == "NONE"
    cands = r["evaluation"]["accumulation"]["candidates"]
    assert {c["why"] for c in cands} <= {"ACCUM_MARGINAL_EV_BELOW_MIN",
                                          "ACCUM_NOT_HELD"}


# ------------------------------------------------------------ accumulation

def test_extend_is_a_maker_buy_on_the_held_side():
    r = acc()
    (o,) = places(r)
    assert (o["side"], o["price"], o["post_only"], o["intent"], o["reason"]) \
        == (C.UP, D("0.60"), True, "BUY", C.ACCUM_REASON)
    assert o["qty"] >= P.min_qty
    tr = r["evaluation"]["accumulation"]
    assert tr["role"] == "EXTEND" and D(tr["marginal_ev_usd"]) > 0
    assert D(tr["floor_after"]) < D(tr["floor_before"])  # honest: risk grows
    assert r["action"] == C.ADD_FAVORITE


def test_repeat_same_side_fills_keep_extending():
    inv = dict(UP8)
    sent = []
    roomy = C.Params(**dict(G.STRADDLE, straddle_max_unmatched_usd=D("0.30"),
                            straddle_max_window_loss_usd=D("0.30")))
    for _ in range(3):
        (o,) = places(acc(inv=inv, params=roomy))
        sent.append(o)
        q = D(inv["UP"]["qty"]) + o["qty"]
        c = D(inv["UP"]["cost"]) + o["qty"] * o["price"]
        inv = {"UP": {"qty": str(q), "cost": str(c)}}   # it filled
    assert [o["side"] for o in sent] == [C.UP] * 3


def test_asymmetric_inventory_and_no_forced_pairing():
    inv = {"UP": {"qty": "0.16", "cost": "0.096"},
           "DOWN": {"qty": "0.05", "cost": "0.019"}}
    r = acc(inv=inv)
    assert [o["side"] for o in places(r)] == [C.UP]     # heavy side again
    # the lighter side is never bought to balance: its marginal EV is < 0
    r2 = acc(inv=inv, p="0.95")
    assert all(o["side"] == C.UP for o in places(r2))


def test_flat_window_is_left_to_the_baseline_opening():
    r = acc(inv={})
    assert places(r) == []
    assert why(r) == "ACCUM_NO_CANDIDATE"


def test_replenishment_requotes_then_replaces():
    stale = {"id": "a1", "side": "UP", "price": "0.57", "qty": "0.05",
             "age_s": 3, "reason": C.ACCUM_REASON}
    r = acc(rest=[stale])
    assert [c["id"] for c in cancels(r)] == ["a1"] and places(r) == []
    assert why(r) == "ACCUM_REQUOTE_CANCEL"
    # same price as the bid: it is kept, counted, not duplicated
    keep = dict(stale, price="0.60")
    r = acc(rest=[keep])
    assert cancels(r) == [] and places(r) == []
    # once it filled (no longer resting), the side is replenished
    inv = {"UP": {"qty": "0.13", "cost": "0.078"}}
    assert [o["side"] for o in places(acc(inv=inv))] == [C.UP]


def test_boundary_prices_never_quote():
    for b, a in (("0.02", "0.04"), ("0.97", "0.99"), ("0.01", "0.02")):
        inv = {"UP": {"qty": "0.08", "cost": "0.01"},
               "DOWN": {"qty": "0.08", "cost": "0.01"}}
        r = acc(inv=inv, book={"bid": b, "ask": a, "age_s": 0.1},
                p="0.999" if D(b) > D("0.5") else "0.001")
        assert places(r) == [], (b, a)


def test_stale_inputs_stop_and_withdraw_our_resting_order():
    mine = {"id": "a1", "side": "UP", "price": "0.60", "qty": "0.05",
            "age_s": 3, "reason": C.ACCUM_REASON}
    other = {"id": "s1", "side": "DOWN", "price": "0.36", "qty": "0.05",
             "age_s": 3, "reason": "STRADDLE_LEG"}
    for kw, w in ((dict(age=None), "ACCUM_P_STALE"),
                  (dict(age=30.0), "ACCUM_P_STALE"),
                  (dict(p=None), "ACCUM_P_UNREADABLE"),
                  (dict(book={"bid": "0.60", "ask": "0.62", "age_s": 9}),
                   "ACCUM_BOOK_STALE"),
                  (dict(book={"bid": None, "ask": "0.62", "age_s": 0}),
                   "ACCUM_BOOK_UNREADABLE")):
        r = acc(rest=[mine, other], **kw)
        assert why(r) == w and places(r) == []
        assert [c["id"] for c in cancels(r)] == ["a1"]   # only our own


def test_time_to_expiry_cutoff_and_taper():
    assert places(acc(t=270.0)) == []
    assert places(acc(t=-1.0)) == [] and why(acc(t=-1.0)) == \
        "ACCUM_CLOCK_UNREADABLE"
    early, late = places(acc(t=60.0)), places(acc(t=200.0))
    assert late and early and late[0]["qty"] <= early[0]["qty"]


def test_loss_stop_blocks_and_cancels():
    mine = {"id": "a1", "side": "UP", "price": "0.60", "qty": "0.05",
            "age_s": 3, "reason": C.ACCUM_REASON}
    r = acc(rest=[mine], room="0")
    assert why(r) == "ACCUM_LOSS_STOP" and places(r) == []
    assert [c["id"] for c in cancels(r)] == ["a1"]
    # small loss room shrinks or refuses, never exceeds
    r = acc(room="0.06")
    for o in places(r):
        assert D(r["evaluation"]["accumulation"]["worst_after"]) <= D("0.06")


def test_caps_bind_and_unset_caps_refuse():
    full = {"UP": {"qty": "0.50", "cost": "0.30"}}         # side cap 0.30
    r = acc(inv=full)
    assert places(r) == [] and why(r) in ("ACCUM_SIDE_CAP",
                                          "ACCUM_UNMATCHED_CAP",
                                          "ACCUM_WORST_CASE_FLOOR")
    nocap = C.Params(**dict(G.STRADDLE, straddle_max_side_usd=D("0")))
    assert why(acc(params=nocap)) == "ACCUM_CAPS_UNSET"
    # every admitted add keeps side, unmatched and window-loss inside caps
    for q in ("0.02", "0.08", "0.12", "0.15"):
        inv = {"UP": {"qty": q, "cost": str(D(q) * D("0.6"))}}
        for o in places(acc(inv=inv)):
            assert D(q) * D("0.6") + o["qty"] * o["price"] <= D("0.30")
            assert C._prospective_unmatched_usd(
                C.UP, o["price"], o["qty"], C._read_inventory(inv), []) \
                <= D("0.10")


def test_pending_orders_count_as_exposure():
    inv = {"UP": {"qty": "0.08", "cost": "0.048"}}
    alone = places(acc(inv=inv))[0]["qty"]
    rest = [{"id": "s1", "side": "UP", "price": "0.58", "qty": "0.05",
             "age_s": 3, "reason": "STRADDLE_LEG"}]
    # a resting core order on the side: no second order there
    assert places(acc(inv=inv, rest=rest)) == []
    # a resting order on the OTHER side and a queued core PLACE both enter
    # the worst case and the exposure sum
    q = C._place(C.DOWN, D("0.36"), D("0.10"), "STRADDLE_LEG")
    r = acc(inv=inv, orders=[q])
    tr = r["evaluation"]["accumulation"]
    assert D(tr["worst_now"]) > D("0")
    for o in places(r):
        if o["reason"] == C.ACCUM_REASON:
            assert o["qty"] <= alone
    tight = C.Params(**dict(G.STRADDLE, max_exposure_usd=D("0.08")))
    assert [o for o in places(acc(inv=inv, orders=[q], params=tight))
            if o["reason"] == C.ACCUM_REASON] == []


def test_taker_is_logged_never_executable():
    r = acc(p="0.99")
    for c in r["evaluation"]["accumulation"]["candidates"]:
        assert c["taker_eval"]["executable"] is False
    assert all(o["post_only"] is True for o in places(r))


def test_errors_fail_closed():
    r = acc(inv="garbage")
    assert places(r) == [] and why(r) == "ACCUM_STATE_UNREADABLE"


# ---------------------------------------------------------- default off

def _digest(x):
    return hashlib.sha256((json.dumps(x, sort_keys=True) + "\n").encode()
                          ).hexdigest()


def test_default_off_decisions_identical_to_2c252665():
    assert _digest(G.run()) == GOLDEN_2C252665


def test_baseline_arm_identical_to_pre_existing_lane():
    assert _digest(G.run({"mode": "ALTERNATE", "arm": "BASELINE",
                          "on": False})) == GOLDEN_2C252665


def test_accumulation_arm_never_changes_core_orders():
    base, on = G.run(), G.run(ON)
    for b, o in zip(base, on):
        core = [x for x in o["orders"] if x.get("reason") not in (
            C.ACCUM_REASON, "ACCUM_STOP", "ACCUM_REQUOTE")]
        assert core == b["orders"]
        added = [x for x in o["orders"] if x not in core]
        assert all(x["op"] == "CANCEL" or x["post_only"] is True
                   for x in added)


# --------------------------------------------------------- schedule

def _slug(t):
    return "cpc-btc-updown-5m-%s" % t.strftime("%Y-%m-%d-%H%Mz")


T0 = dt.datetime(2030, 1, 7, 15, 5, tzinfo=UTC)
SLUGS = [_slug(T0 + dt.timedelta(minutes=5 * i)) for i in range(24)]


def _doc(**over):
    d = {"class": PROBE.CAMPAIGN_CLASS,
         "acknowledgement": PROBE.CAMPAIGN_ACKNOWLEDGEMENT,
         "entry_ev": "UNPROVEN", "markets": SLUGS,
         "issued_utc": "2030-01-07T14:35:00Z",
         "expires_utc": "2030-01-07T17:05:00Z",
         "max_window_loss_usd": "0.20", "max_campaign_loss_usd": "0.60",
         "nonce": "n" * 12, "accumulation": PROBE.ACCUMULATION_SCHEDULE}
    d.update(over)
    return json.dumps(d)


def _env(doc=None, flag="ALTERNATE", sha="auto"):
    doc = doc or _doc()
    e = {PROBE.CAMPAIGN_DOC_ENV: doc,
         PROBE.LOSS_HALT_ENV: json.dumps({"max_loss_usd": "0.60"})}
    if sha == "auto":
        sha = PROBE.campaign_document_sha256(doc)
    if sha is not None:
        e[PROBE.ACCUMULATION_DOC_SHA256_ENV] = sha
    if flag is not None:
        e[PROBE.ACCUMULATION_ENV] = flag
    return e


def test_strict_alternation_starting_with_baseline():
    env = _env()
    arms = [PROBE.accumulation_arm(s, {"ok": True, "market": s}, env=env)
            for s in SLUGS]
    assert [a["arm"] for a in arms] == ["BASELINE", "ACCUMULATION"] * 12
    assert [a["on"] for a in arms] == [False, True] * 12
    sha = PROBE.campaign_document_sha256(env[PROBE.CAMPAIGN_DOC_ENV])
    assert {a["document_sha256"] for a in arms} == {sha}
    assert all(PROBE.CAMPAIGN_DOC_ENV not in json.dumps(a) for a in arms)


def test_alternation_fails_closed_to_baseline():
    s = SLUGS[1]
    ok = {"ok": True, "market": s}
    assert PROBE.accumulation_arm(s, ok, env=_env(flag=None))["mode"] == "OFF"
    assert PROBE.accumulation_arm(s, ok, env=_env(flag="ON"))["mode"] == "OFF"
    for probe in (None, {"ok": False, "market": s}, {"ok": True, "market": "x"}):
        assert PROBE.accumulation_arm(s, probe, env=_env())["on"] is False
    plain = json.loads(_doc())
    plain.pop("accumulation")
    a = PROBE.accumulation_arm(s, ok, env=_env(json.dumps(plain)))
    assert a["on"] is False and a["arm"] == "BASELINE"
    a = PROBE.accumulation_arm("cpc-btc-updown-5m-2031-01-01-0000z", ok,
                               env=_env())
    assert a["on"] is False and a["why"] == "MARKET_NOT_IN_CAMPAIGN"


def test_campaign_document_accepts_only_the_exact_schedule():
    now = T0 + dt.timedelta(minutes=5, seconds=1)
    ok = PROBE.read_campaign_document(SLUGS[1], now, env=_env())
    assert ok["ok"] is True and ok["campaign_windows"] == 24
    bad = PROBE.read_campaign_document(
        SLUGS[1], now, env=_env(_doc(accumulation="ALWAYS")))
    assert bad["reason"] == "PROBE_ACCUMULATION_SCHEDULE_UNKNOWN"


def test_env_names_agree():
    assert X.ACCUMULATION_ENV == PROBE.ACCUMULATION_ENV


def test_arming_package_generator_validates_24_alternating_windows(capsys):
    sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
    from scripts import l5_btc5m_arming_package as GEN
    rc = GEN.main(["--t0", "2030-01-07T15:05Z", "--issued",
                   "2030-01-07T14:35Z", "--campaign-id", "dummy",
                   "--deployment", "dummy", "--accumulation",
                   "--campaign-loss-usd", "0.60",
                   #: required since b5f75e4ec; a fixture day with no loss
                   "--day-realized-usd", "0"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["validation"]["ok"] is True
    assert out["windows"] == 24
    env = json.loads(out["variables"]["L5_PERSISTENT_ENVELOPE"])
    assert env["taker_allowed"] is False                    # maker-only
    probe = json.loads(out["variables"]["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])
    assert probe["accumulation"] == PROBE.ACCUMULATION_SCHEDULE
    assert probe["max_campaign_loss_usd"] == "0.60"
    assert probe["max_window_loss_usd"] == "0.20"
    assert out["campaign_document_sha256"] == \
        out["variables"]["L5_BTC5M_ACCUMULATION_DOC_SHA256"]
    assert env["strategies"] == ["STRADDLE", "ACCUMULATE"]
    # the arm computes the SAME hash from the same document
    a = PROBE.accumulation_arm(SLUGS[0], None, env={
        PROBE.ACCUMULATION_ENV: "ALTERNATE",
        PROBE.CAMPAIGN_DOC_ENV:
            out["variables"]["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"],
        PROBE.ACCUMULATION_DOC_SHA256_ENV:
            out["variables"]["L5_BTC5M_ACCUMULATION_DOC_SHA256"]})
    assert a["document_sha256"] == out["campaign_document_sha256"]
    # without --accumulation the envelope is exactly STRADDLE
    GEN.main(["--t0", "2030-01-07T15:05Z", "--issued", "2030-01-07T14:35Z",
              "--campaign-id", "dummy", "--deployment", "dummy",
              "--campaign-loss-usd", "0.60"])
    plain = json.loads(capsys.readouterr().out)
    assert json.loads(plain["variables"]["L5_PERSISTENT_ENVELOPE"])[
        "strategies"] == ["STRADDLE"]
    assert "L5_BTC5M_ACCUMULATION_DOC_SHA256" not in plain["variables"]


# ------------------------------------------------------------ executor

def _accum_env(monkeypatch, market=MARKET):
    prev = "cpc-btc-updown-5m-2026-11-11-1155z"
    doc = json.dumps({"accumulation": PROBE.ACCUMULATION_SCHEDULE,
                      "markets": [prev, market]})
    monkeypatch.setenv(PROBE.ACCUMULATION_ENV, "ALTERNATE")
    monkeypatch.setenv(PROBE.CAMPAIGN_DOC_ENV, doc)
    monkeypatch.setenv(PROBE.ACCUMULATION_DOC_SHA256_ENV,
                       PROBE.campaign_document_sha256(doc))


def _probe_ok(**_kw):
    return {"present": True, "ok": True, "market": MARKET,
            "max_window_loss_usd": "0.20"}


def test_executor_passes_the_arm_and_reports_it(tmp_path, armed,
                                                 monkeypatch):
    seen = []

    def decide(**kw):
        seen.append(kw.get("accumulation"))
        return {"action": "HOLD_OR_SKIP", "why": "X", "orders": [],
                "evaluation": {"accumulation": {"why": "W"}}}
    monkeypatch.setattr(C, "decide", decide)
    rep = Rig(tmp_path).step()
    assert seen == [None] and "accumulation_arm" not in rep   # default off
    _accum_env(monkeypatch)
    rep = Rig(tmp_path / "b", ev_waiver_fn=_probe_ok, accum_arm_fn=PROBE.accumulation_arm).step()
    assert rep["accumulation_arm"]["arm"] == "ACCUMULATION"
    assert seen[-1]["on"] is True and rep["accumulation_eval"] == {"why": "W"}
    # without the probe verdict: baseline, nothing passed
    rep = Rig(tmp_path / "c", accum_arm_fn=PROBE.accumulation_arm).step()
    assert rep["accumulation_arm"]["arm"] == "BASELINE" and seen[-1] is None
    # an executor built without the hook: BASELINE, fail closed
    rep = Rig(tmp_path / "d", ev_waiver_fn=_probe_ok).step()
    assert rep["accumulation_arm"]["why"] == "ARM_FN_NOT_WIRED"
    assert seen[-1] is None


def test_restart_keeps_arm_and_our_resting_order(tmp_path, armed,
                                                 monkeypatch):
    _accum_env(monkeypatch)
    o = dict(place(), reason=C.ACCUM_REASON)
    scripted(monkeypatch, o)
    r = Rig(tmp_path, ev_waiver_fn=_probe_ok, accum_arm_fn=PROBE.accumulation_arm)
    a1 = r.step()["accumulation_arm"]
    r.restart()
    rest = r.ex._resting(MARKET, r.now)
    assert [x["reason"] for x in rest] == [C.ACCUM_REASON]
    scripted(monkeypatch)
    a2 = r.tick().step()["accumulation_arm"]
    assert a1 == a2
    res = acc(rest=[dict(x, price=str(x["price"]), qty=str(x["qty"]))
                    for x in rest],
              book={"bid": "0.58", "ask": "0.62", "age_s": 0.1})
    assert why(res) != "ACCUM_REQUOTE_CANCEL" and places(res) == []


@pytest.mark.parametrize("outcome", sorted(OUTCOMES))
def test_submit_evidence_under_accumulation_arm_every_outcome(
        outcome, tmp_path, armed, capsys, monkeypatch):
    monkeypatch.setenv(X.SUBMIT_EVIDENCE_LOG_ENV, "YES")
    monkeypatch.setenv(CA.ROOT_ENV, str(tmp_path / "auth_root"))
    monkeypatch.setenv(AUTH.LEDGER_ENV, str(tmp_path / "auth" / "a.jsonl"))
    _accum_env(monkeypatch)
    r = Rig(tmp_path, ev_waiver_fn=_probe_ok, accum_arm_fn=PROBE.accumulation_arm)
    scripted(monkeypatch, dict(place(), reason=C.ACCUM_REASON))
    OUTCOMES[outcome](r, monkeypatch)
    if outcome == "GUARD_REFUSED":
        scripted(monkeypatch, dict(place(post_only=False),
                                   reason=C.ACCUM_REASON))
    r.step()
    ev = _ev(capsys.readouterr().out)
    assert [e["outcome"] for e in ev] == [outcome]
    assert ev[0]["accumulation_arm"] == "ACCUMULATION"
    assert ev[0]["reason"] == C.ACCUM_REASON
    assert ev[0]["strategy"] == "ACCUMULATE"


def test_submit_evidence_has_no_arm_key_when_off(tmp_path, armed, capsys,
                                                  monkeypatch):
    monkeypatch.setenv(X.SUBMIT_EVIDENCE_LOG_ENV, "YES")
    scripted(monkeypatch, place())
    Rig(tmp_path).step()
    ev = _ev(capsys.readouterr().out)
    assert ev and "accumulation_arm" not in ev[0]
    assert "reason" not in ev[0] and "strategy" not in ev[0]


def _rig_scenario(tmp_path):
    r = Rig(tmp_path)
    reps = [r.step()]
    r.venue.fill("v1")
    for p in ("0.75", "0.80", "0.30"):
        reps.append(r.tick(5).step(p_up=p))
    drop = ("client_order_id", "created_at", "claim_sid", "utc", "step_id")

    def clean(x):
        if isinstance(x, dict):
            return {k: clean(v) for k, v in x.items() if k not in drop}
        if isinstance(x, list):
            return [clean(v) for v in x]
        return x
    out = clean(json.loads(json.dumps(
        [reps, r.venue.sent, list(r.ex.orders().values())],
        sort_keys=True, default=str)))
    return _digest(out)


#: `_rig_scenario` digest computed against 2c252665
RIG_2C252665 = "9c5d00432c5fa40320d203591efe31c805013bd15962356e1ba54856c3165455"


def test_executor_default_off_identical_to_2c252665(tmp_path, armed):
    assert _rig_scenario(tmp_path) == RIG_2C252665



# ================================================== review fixes (#2..#6)

MINE = {"id": "a1", "side": "UP", "price": "0.60", "qty": "0.05",
        "age_s": 3, "reason": C.ACCUM_REASON}


def _core(monkeypatch, res):
    monkeypatch.setattr(C, "_decide_core", lambda **kw: dict(
        res, evaluation=dict(res.get("evaluation") or {})))


def _dec_on(**kw):
    a = dict(book=BOOK, t_in_window_s=60.0, inventory=UP8, resting=[],
             params=P, p_up="0.80", p_age_s=1.0, loss_room_usd="0.50",
             accumulation=ON)
    a.update(kw)
    return C.decide(**a)


@pytest.mark.parametrize("w", [
    "BOOK_STALE", "BOOK_UNUSABLE", "TIME_UNREADABLE", "PARAMS_UNREADABLE",
    "FILL_MODEL_UNMEASURED", "VENUE_CONSTRAINTS_DISAGREE:tick=1/2",
    "VENUE_CONSTRAINTS_UNVERIFIED", "WINDOW_OVER", "P_UP_UNREADABLE"])
def test_never_runs_on_a_blocking_core_hold(monkeypatch, w):
    _core(monkeypatch, {"action": C.HOLD_OR_SKIP, "why": w, "orders": []})
    r = _dec_on(resting=[MINE])
    assert places(r) == []
    assert [c["id"] for c in cancels(r)] == ["a1"]
    assert why(r).startswith("ACCUM_CORE_BLOCKED")


def test_never_runs_past_no_new_entry_or_on_a_cancelling_hold(monkeypatch):
    _core(monkeypatch, {"action": C.HOLD_OR_SKIP, "why": "X", "orders": []})
    r = _dec_on(t_in_window_s=P.no_new_entry_after_s, resting=[MINE])
    assert why(r) == "ACCUM_PAST_NO_NEW_ENTRY" and places(r) == []
    assert why(_dec_on(t_in_window_s=-1)) == "ACCUM_CLOCK_UNREADABLE"
    _core(monkeypatch, {"action": C.HOLD_OR_SKIP, "why": "X",
                        "orders": [{"op": "CANCEL", "id": "a1"}]})
    r = _dec_on(resting=[MINE])
    assert why(r) == "ACCUM_CORE_CANCELLING_HOLD" and places(r) == []
    assert [c["id"] for c in cancels(r)] == ["a1"]       # not duplicated


def test_runs_on_an_ordinary_hold(monkeypatch):
    _core(monkeypatch, {"action": C.HOLD_OR_SKIP, "why": "EV_BELOW_MIN",
                        "orders": []})
    assert [o["reason"] for o in places(_dec_on())] == [C.ACCUM_REASON]


def test_book_age_aligned_with_stale_book_s():
    b = {"bid": "0.60", "ask": "0.62", "age_s": P.stale_book_s + 0.5}
    assert why(acc(book=b)) == "ACCUM_BOOK_STALE"


def test_fixture_straddle_params_are_readable():
    r = C.decide(book=BOOK, t_in_window_s=30.0, inventory={}, resting=[],
                 params=P, p_up="0.75", p_source="T", p_age_s=1.0)
    assert r["why"] != "PARAMS_UNREADABLE"


def test_final_45s_withdraws_our_resting_order():
    r = acc(rest=[MINE], t=P.window_s - 44)
    assert why(r) == "ACCUM_TOO_LATE" and places(r) == []
    assert [c["id"] for c in cancels(r)] == ["a1"]


def test_error_withdraws_our_resting_order(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(C, "_accumulate", boom)
    r = acc(rest=[MINE])
    assert why(r) == "ACCUM_ERROR:RuntimeError" and places(r) == []
    assert [c["id"] for c in cancels(r)] == ["a1"]


def test_never_both_sides_at_once():
    inv = {"UP": {"qty": "0.08", "cost": "0.048"},
           "DOWN": {"qty": "0.08", "cost": "0.02"}}
    down_mine = dict(MINE, side="DOWN", price="0.38")
    # p favours UP strongly, ours rests on DOWN: no UP add while it rests
    r = acc(inv=inv, rest=[down_mine], p="0.95")
    assert [o for o in places(r)] == []


def test_accumulation_orders_carry_their_own_strategy():
    (o,) = places(acc())
    assert o["strategy"] == C.ACCUM_STRATEGY == "ACCUMULATE"
    assert X._strategy_of(o) == "ACCUMULATE"
    assert X._strategy_of({"reason": C.ACCUM_REASON}) == "ACCUMULATE"


def test_winwin_narrowing_applies_to_the_accumulation_place(monkeypatch):
    monkeypatch.setenv(C.WINWIN_ENV, "ON")
    _core(monkeypatch, {"action": C.HOLD_OR_SKIP, "why": "EV_BELOW_MIN",
                        "orders": []})
    r = _dec_on()
    assert "winwin" in r["evaluation"]["accumulation"]
    for o in places(r):
        assert o["reason"] == C.ACCUM_REASON and o["post_only"] is True
        assert o["price"] <= D("0.60")


def test_arm_hash_must_match_the_configured_expected_hash():
    s = SLUGS[1]
    ok = {"ok": True, "market": s}
    a = PROBE.accumulation_arm(s, ok, env=_env(sha=None))
    assert a["on"] is False and a["why"] == "EXPECTED_HASH_NOT_SET"
    a = PROBE.accumulation_arm(s, ok, env=_env(sha="0" * 64))
    assert a["on"] is False and a["why"] == "DOCUMENT_HASH_MISMATCH"
    # canonical: whitespace and key order do not change the hash
    d = _doc()
    spaced = json.dumps(json.loads(d), indent=3, sort_keys=False)
    assert PROBE.campaign_document_sha256(spaced) == \
        PROBE.campaign_document_sha256(d)
    assert PROBE.accumulation_arm(
        s, ok, env=_env(spaced, sha=PROBE.campaign_document_sha256(d))
    )["on"] is True


def test_evidence_arm_is_per_executor():
    assert not hasattr(X, "_EVIDENCE_ARM")


# ------------------------------------------- executor: withdraw / yield

def _rest_reasons(r):
    return sorted(x["reason"] for x in r.ex._resting(MARKET, r.now))


def test_executor_withdraws_our_order_when_the_arm_is_not_on(
        tmp_path, armed, monkeypatch):
    _accum_env(monkeypatch)
    r = Rig(tmp_path, ev_waiver_fn=_probe_ok, accum_arm_fn=PROBE.accumulation_arm)
    scripted(monkeypatch, dict(place(), reason=C.ACCUM_REASON))
    r.step()
    assert _rest_reasons(r) == [C.ACCUM_REASON]
    monkeypatch.delenv(PROBE.ACCUMULATION_ENV)            # switch off
    scripted(monkeypatch)
    rep = r.tick().step()
    assert r.venue.cancelled_ids() == ["v1"]              # exact id only
    assert rep["accumulation_housekeeping"][0]["why"] == "ACCUM_ARM_NOT_ON"
    assert _rest_reasons(r) == []


def test_executor_does_not_touch_other_orders_when_off(
        tmp_path, armed, monkeypatch):
    scripted(monkeypatch, place())
    r = Rig(tmp_path)
    r.step()
    scripted(monkeypatch)
    rep = r.tick().step()
    assert r.venue.cancelled_ids() == []
    assert "accumulation_housekeeping" not in rep


def test_executor_yields_the_slot_to_a_core_place(tmp_path, armed,
                                                   monkeypatch):
    _accum_env(monkeypatch)
    r = Rig(tmp_path, ev_waiver_fn=_probe_ok, accum_arm_fn=PROBE.accumulation_arm, max_live_orders=2)
    scripted(monkeypatch, place(), dict(place(price="0.57"),
                                        reason=C.ACCUM_REASON))
    r.step()
    assert len(r.ex.live_orders()) == 2
    scripted(monkeypatch, place(side="DOWN", price="0.36"),
             dict(place(price="0.56"), reason=C.ACCUM_REASON))
    rep = r.tick().step()
    assert r.venue.cancelled_ids() == ["v2"]              # ours yielded
    assert [s["side"] for s in r.venue.sent] == ["UP", "UP", "DOWN"]
    assert "MAX_LIVE_ORDERS" not in [x["reason"] for x in rep["refused"]]
    assert rep["accumulation_housekeeping"][0]["why"] == "ACCUM_YIELD_SLOT"


# ------------------------------------- executor: real persistent envelope

def _envelope(monkeypatch, tmp_path, strategies):
    from src import l5_persistent_mode as PM
    T = dt.datetime(2026, 11, 11, 12, 0, 30, tzinfo=UTC)
    monkeypatch.setenv(PM.DEPLOYMENT_ENV, "accum-test")
    monkeypatch.setenv(PM.ENVELOPE_ENV, json.dumps({
        "approved": True, "mode": "PERSISTENT", "deployment": "accum-test",
        "strategies": strategies, "series": ["cpc-btc-updown-5m-"],
        "taker_allowed": False, "max_aggregate_usd": "5",
        "max_per_market_usd": "5", "max_daily_loss_usd": "5",
        "nonce": "accum-test-0001"}))
    monkeypatch.setenv(X.CAMPAIGN_LOSS_HALT_ENV, json.dumps({
        "campaign_id": "accum-test",
        "started_utc": (T - dt.timedelta(minutes=5)).isoformat(),
        "issued_utc": (T - dt.timedelta(minutes=5)).isoformat(),
        "expires_utc": (T + dt.timedelta(hours=6)).isoformat(),
        "max_loss_usd": "5", "venue_results": {}}))
    monkeypatch.setenv(PM.STATE_PATH_ENV, str(tmp_path / "state.json"))
    PM.write_state(PM.ARMED, why="test", now=T)


@pytest.mark.parametrize("strategies,ok", [
    (["STRADDLE", "ACCUMULATE"], True), (["STRADDLE"], False)])
def test_envelope_authorizes_accumulate_only_when_listed(
        tmp_path, armed, monkeypatch, strategies, ok):
    _envelope(monkeypatch, tmp_path, strategies)
    _accum_env(monkeypatch)
    scripted(monkeypatch, C._place(C.UP, D("0.58"), D("0.17"),
                                   C.ACCUM_REASON) | {
                                       "strategy": C.ACCUM_STRATEGY})
    r = Rig(tmp_path, ev_waiver_fn=_probe_ok, accum_arm_fn=PROBE.accumulation_arm)
    rep = r.step()
    if ok:
        assert len(r.venue.sent) == 1, rep["refused"]
        (row,) = r.ex.orders().values()
        assert row["strategy"] == "ACCUMULATE"
    else:
        assert r.venue.sent == []
        assert any("STRATEGY_NOT_AUTHORIZED" in str(x["reason"])
                   for x in rep["refused"]), rep["refused"]



@pytest.mark.parametrize("w", ["TAKER_ORDER_SUPPRESSED", "ORDER_OUT_OF_RANGE"])
@pytest.mark.parametrize("rest", [[], [MINE]])
def test_no_accumulation_on_suppressed_or_out_of_range(monkeypatch, w, rest):
    _core(monkeypatch, {"action": C.HOLD_OR_SKIP, "why": w, "orders": []})
    r = _dec_on(resting=rest)
    assert [o for o in places(r) if o.get("reason") == C.ACCUM_REASON] == []
    assert why(r).startswith("ACCUM_CORE_BLOCKED")
    assert [c["id"] for c in cancels(r)] == [o["id"] for o in rest]



# ------------------------------------------------ STEP line (logging only)

def test_step_fields_absent_when_switch_unset(monkeypatch):
    from src import l5_btc5m_runner as RUN
    monkeypatch.delenv(PROBE.ACCUMULATION_ENV, raising=False)
    rep = {"accumulation_arm": {"arm": "BASELINE"},
           "accumulation_eval": {"why": "W"}}
    assert RUN.accumulation_step_fields(rep) == {}


def test_step_fields_carry_arm_reason_and_eval_including_refusals(
        monkeypatch):
    from src import l5_btc5m_runner as RUN
    monkeypatch.setenv(PROBE.ACCUMULATION_ENV, "ALTERNATE")
    rep = {"accumulation_arm": {"mode": "ALTERNATE", "arm": "BASELINE",
                                "on": False, "why": "EXPECTED_HASH_NOT_SET"},
           "accumulation_eval": {"action": "NONE",
                                 "why": "ACCUM_CORE_BLOCKED:BOOK_STALE"}}
    f = RUN.accumulation_step_fields(rep)
    assert f["accumulation_arm"]["arm"] == "BASELINE"
    assert f["accumulation_arm_reason"] == "EXPECTED_HASH_NOT_SET"
    assert f["accumulation_eval"]["why"] == "ACCUM_CORE_BLOCKED:BOOK_STALE"
    json.dumps(f)
    assert RUN.accumulation_step_fields({"accumulation_arm": 5}) \
        ["accumulation_arm_reason"] is None


def test_step_line_includes_the_fields():
    from src import l5_btc5m_runner as RUN
    import inspect
    src = inspect.getsource(RUN)
    i = src.index('self._log("L5_BTC5M_STEP", {')
    #: the loop's between-steps wait: `wake_wait`, or (since F2) its
    #: `stale_recompute_wait` wrapper, which is exactly `wake_wait` when off
    ends = [src.find(m, i) for m in ("_wk = wake_wait(",
                                     "_wk = stale_recompute_wait(")]
    j = min(e for e in ends if e >= 0)
    assert "**accumulation_step_fields(rep)})" in src[i:j]


def test_executor_report_carries_eval_on_refusal(tmp_path, armed,
                                                 monkeypatch):
    _accum_env(monkeypatch)
    monkeypatch.setattr(C, "_decide_core", lambda **kw: {
        "action": C.HOLD_OR_SKIP, "why": "BOOK_STALE", "orders": [],
        "evaluation": {}, "exposure": None})
    rep = Rig(tmp_path, ev_waiver_fn=_probe_ok,
              accum_arm_fn=PROBE.accumulation_arm).step()
    assert rep["accumulation_arm"]["arm"] == "ACCUMULATION"
    assert rep["accumulation_eval"]["why"].startswith("ACCUM_CORE_BLOCKED")
