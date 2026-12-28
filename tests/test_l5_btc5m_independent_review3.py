"""BTC5m INDEPENDENT ACCUMULATION V1: THE THIRD REVIEW'S FINDINGS, each with its test.

OFFLINE. Simulated venue and a recording HTTP double; nothing is sent anywhere and nothing is armed.

  1. THE REAL TRANSPORT DOOR UNDER THE REAL EXECUTOR. Every order the executor hands to the simulated venue
     first goes through the real `PmusTransport.submit` (series BTC5M) on a recording HTTP double, on the
     same thread, with the executor's own hooks (`_order_check`, `_final_check`) in force. Good orders pass
     through; a body changed after its preview is not POSTed; a state change made during the preview round
     trip is stopped by the POST-stage run of the executor's check, with the negative control that the same
     change IS POSTed when that check is off.
  2. A REFUSAL RAISED BY THE TRANSPORT'S OWN FINAL GATE is a pre-send abort, not SUBMIT_UNCERTAIN.
  3. A RESEARCH VARIANT IS OFFLINE-ONLY: refused at arming and on every step unless the offline-simulation
     variable names it; the package tool reports its package not ok and never writes that variable; with the
     variable the real transport sends nothing.
  4. THE GRANT STATES NO CANCEL COUNT. Cancel requests are not bounded by a counter and are never withheld.
  5. The per-step pin check also runs when a grant document states a variant and the lane runs the default.
  6. What the final check does NOT enforce is pinned as such (a deeper bid; no re-read after the preview; a
     venue that rejects every order is sent one order per step up to the window cap).
"""
from __future__ import annotations

import copy
import datetime as dt
import json
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_execution as X
from src import l5_btc5m_hard_expiry as HX
from src import l5_order_body as OB
from src import l5_pmus_transport as PT
from tests import l5_btc5m_independent_admission as IA
from tests import l5_btc5m_independent_economics as ECON
from tests import l5_btc5m_inventory_first_admission as IFA
from tests import test_l5_btc5m_execution as T5
from tests import test_l5_btc5m_independent_admission as T
from tests import test_l5_btc5m_independent_final as TF

OTHER_WINDOW = "cpc-btc-updown-5m-2030-01-01-0000z"
OFFLINE = X.INDEPENDENT_RESEARCH_OFFLINE_ONLY


# ============================================================== the door: real transport under the executor

def install(mp, st, after_preview=None, slug=None, raise_instead=None, post_attempted=False):
    """Route `T5.Venue.submit` through a REAL PmusTransport on a recording HTTP double first.

    `after_preview(body, intent, st)` runs when the preview has been answered and before the order POST is
    built from the SAME body object. `slug`: the transport object's market (default: the order's own).
    `raise_instead`: an exception factory used in place of the transport (to grade how it is booked).
    `post_attempted`: the executor's transport says an order POST was attempted."""
    st.update(wire=[], exc=[], ex=None, installed=[])
    real_submit, real_env, real_place = T5.Venue.submit, OB.preview_envelope, X.Btc5mExecutor._place   # noqa: SLF001
    shared = []

    def place(self, *a, **k):
        st["ex"] = self
        return real_place(self, *a, **k)

    def envelope(body):
        shared.append(body)                                  # the ONE body used for the preview and the POST
        return real_env(body)

    def submit(self, intent):
        if post_attempted:
            self.order_post_attempted = True
        if raise_instead is not None:
            exc = raise_instead()
            st["exc"].append("%s:%s" % (type(exc).__name__, exc))
            raise exc
        wire = TF.Wire(on_preview=(lambda _req: after_preview(shared[-1], intent, st)) if after_preview else None)
        t = PT.PmusTransport(market_slug=slug or intent["market"], series="BTC5M", http=wire,
                             limiter=PT.RateLimiter(), now_fn=lambda: None)
        t.armed = True
        st["installed"].append(HX.FINAL_CHECK.get() is not None)
        try:
            t.submit(intent)
        except Exception as exc:
            st["exc"].append("%s:%s" % (type(exc).__name__, str(exc)[:90]))
            raise
        finally:
            st["wire"].extend(wire.calls)
        return real_submit(self, intent)

    mp.setattr(X.Btc5mExecutor, "_place", place)
    mp.setattr(OB, "preview_envelope", envelope)
    mp.setattr(T5.Venue, "submit", submit)


def paths(st):
    return [p for p, _ in st["wire"]]


def window(env, tmp, name="ia_single_reversal"):
    sc = IA.SCENARIOS[name]
    r = IA.run(IFA.lane_env(env), name, sc["path"], workdir=str(tmp), settle=sc.get("settle", "1"),
               **dict(sc.get("kw") or {}))
    r["refused_all"] = [x for l in (r.get("if") or {}).get("log") or [] for x in l["refused"]]
    return r


def grades(r, env):
    env = IFA.lane_env(env)
    pin = IA.pinned(env)
    return IA.common(r, dict(IFA._limits(env), pin=pin), pin)                             # noqa: SLF001


def test_door_good_orders_of_the_default_package_pass_through_the_real_transport(monkeypatch, tmp_path):
    st = {}
    install(monkeypatch, st)
    r = window(T.env(), tmp_path)
    assert st["installed"] and all(st["installed"])          # the executor's final check guards every send
    assert st["exc"] == [] and grades(r, T.env()) == []
    n = len(IA._sends(r))                                                                 # noqa: SLF001
    assert n >= 2 and paths(st) == ["/v1/order/preview", "/v1/orders"] * n
    for p, b in st["wire"]:
        if p == "/v1/orders":
            assert OB.final_fault({"post_only": True, "mode": "MAKER", "action": "BUY",
                                   "side": "UP" if b["outcomeSide"] == "OUTCOME_SIDE_YES" else "DOWN",
                                   "market": b["marketSlug"], "qty": D(str(b["quantity"])),
                                   "price": (D(b["price"]["value"]) if b["outcomeSide"] == "OUTCOME_SIDE_YES"
                                             else 1 - D(b["price"]["value"]))}, b, b["marketSlug"]) is None
    assert "SUBMIT_UNCERTAIN" not in r["refused_all"]


def _flip(b):
    b["outcomeSide"] = "OUTCOME_SIDE_NO" if b["outcomeSide"] == "OUTCOME_SIDE_YES" else "OUTCOME_SIDE_YES"


BODY_MUTS = {
    "post_only_false": lambda b: b.__setitem__("participateDontInitiate", False),
    "post_only_missing": lambda b: b.pop("participateDontInitiate"),
    "post_only_one": lambda b: b.__setitem__("participateDontInitiate", 1),
    "qty_larger": lambda b: b.__setitem__("quantity", 0.5),
    "qty_zero": lambda b: b.__setitem__("quantity", 0.0),
    "qty_negative": lambda b: b.__setitem__("quantity", -0.1),
    "price_crossing": lambda b: b["price"].__setitem__("value", "0.99"),
    "side_flipped": _flip,
    "sell": lambda b: b.__setitem__("action", "ORDER_ACTION_SELL"),
    "ioc": lambda b: b.__setitem__("tif", OB.TIF_IOC),
    "other_market": lambda b: b.__setitem__("marketSlug", OTHER_WINDOW),
    "slippage": lambda b: b.__setitem__("slippageTolerance", {"ticks": 9}),
    "market_order": lambda b: b.__setitem__("type", "ORDER_TYPE_MARKET"),
    "extra_key": lambda b: b.__setitem__("reduceOnly", False),
}


#: the changes the transport's older preview-echo comparison does NOT see (the echo double answers before the
#: change is made, and these fields are not among the ones it compares)
FINAL_ONLY = ("post_only_false", "post_only_missing", "post_only_one", "price_crossing", "slippage", "extra_key")


@pytest.mark.parametrize("mut", sorted(BODY_MUTS))
def test_door_a_body_changed_after_its_preview_is_never_posted(monkeypatch, tmp_path, mut):
    st = {}
    install(monkeypatch, st, after_preview=lambda b, i, s: BODY_MUTS[mut](b))
    r = window(T.env(), tmp_path)
    assert "/v1/order/preview" in paths(st) and "/v1/orders" not in paths(st), st["exc"]
    assert r["orders"] == []
    if mut in FINAL_ONLY:
        # nothing older sees these: the final validator's POST-stage run is what stops them, and the
        # attempt is booked as given up before the POST, never as an uncertain order
        assert all(e.startswith("RuntimeError:FINAL_") for e in st["exc"]), st["exc"][:2]
        assert "SUBMIT_UNCERTAIN" not in r["refused_all"]
    else:
        # the transport's OLDER rule (the preview echo no longer matches the body) refuses these first.
        # As at 94437d0a0 that refusal is booked SUBMIT_UNCERTAIN in this mode (fail-closed: the order is
        # never sent again and never POSTed); this change does not alter it.
        assert all(e.startswith("PreviewRefused:") for e in st["exc"]), st["exc"][:2]


@pytest.mark.parametrize("mut", FINAL_ONLY)
def test_door_negative_control_with_both_layers_off_the_changed_body_is_posted(monkeypatch, tmp_path, mut):
    """The two layers are what stops it: with the transport gate and the executor check both off, the same
    altered body goes to /v1/orders."""
    st = {}
    install(monkeypatch, st, after_preview=lambda b, i, s: BODY_MUTS[mut](b))
    monkeypatch.setattr(PT, "_final_gate", lambda *a, **k: None)
    monkeypatch.setattr(X.Btc5mExecutor, "_independent_final_fault", lambda self, *a, **k: None)
    try:
        window(T.env(), tmp_path)
    except BaseException:                                                                 # noqa: BLE001
        pass
    assert "/v1/orders" in paths(st)


def _row(ex, intent):
    return ex._ledger["orders"][intent["client_order_id"]]                                # noqa: SLF001


def s_row_filled(b, i, s):
    r = _row(s["ex"], i)
    r["filled_qty"] = r["qty"]                               # zero remaining


def s_row_live(b, i, s):
    _row(s["ex"], i).update(state=X.LIVE, venue_order_id="v-other")


def s_row_cancel_requested(b, i, s):
    _row(s["ex"], i)["cancel_requested"] = True


def s_row_side_flipped(b, i, s):
    r = _row(s["ex"], i)
    r["side"] = "DOWN" if r["side"] == "UP" else "UP"


def s_book_crossing(b, i, s):
    ex = s["ex"]
    px = D(str(i["price"]))
    up = px if i["side"] == "UP" else D(1) - px
    bk = dict(ex._step_book)                                                              # noqa: SLF001
    if i["side"] == "UP":
        bk["bid"], bk["ask"] = str(up - D("0.03")), str(up)                # our side's ask == our price
    else:
        bk["bid"], bk["ask"] = str(up), str(up + D("0.03"))
    ex._step_book = bk                                                                    # noqa: SLF001


def s_second_open_order(b, i, s):
    ex = s["ex"]
    r = copy.deepcopy(_row(ex, i))
    r.update(client_order_id="zz-other", state=X.LIVE, venue_order_id="v-zz")
    ex._ledger["orders"]["zz-other"] = r                                                  # noqa: SLF001


def s_clock_past_270(b, i, s):
    start = HX.slug_window_start(i["market"])
    s["ex"]._now = lambda: start + dt.timedelta(seconds=271)                              # noqa: SLF001


#: stopped ONLY by the POST-stage run of the executor's own check (the pure rule set cannot see them)
STATE_MUTS = {f.__name__: f for f in (s_row_filled, s_row_live, s_row_cancel_requested, s_row_side_flipped,
                                      s_book_crossing, s_second_open_order)}


def _first_two(st):
    return paths(st)[:2]


def _state_run(monkeypatch, tmp_path, mut, validator):
    st = {"n": 0}

    def once(b, i, s):
        s["n"] = s.get("n", 0) + 1
        if s["n"] == 1:
            mut(b, i, s)
    install(monkeypatch, st, after_preview=once)
    if not validator:
        monkeypatch.setattr(X.Btc5mExecutor, "_independent_final_fault", lambda self, *a, **k: None)
    try:
        window(T.env(), tmp_path)
    except BaseException:                                                                 # noqa: BLE001
        pass
    return st


@pytest.mark.parametrize("mut", sorted(STATE_MUTS))
def test_door_a_state_change_during_the_preview_stops_the_post(monkeypatch, tmp_path, mut):
    """Row filled (zero remaining), row already LIVE, cancel requested, row side flipped, a book that now
    crosses, a second open order: each made between the preview and the POST of the first order. The preview
    went out; the order did not."""
    st = _state_run(monkeypatch, tmp_path, STATE_MUTS[mut], True)
    assert _first_two(st)[0] == "/v1/order/preview" and _first_two(st)[1:] != ["/v1/orders"], st["exc"]
    assert st["exc"] and st["exc"][0].startswith("RuntimeError:FINAL_"), st["exc"][:1]


@pytest.mark.parametrize("mut", sorted(STATE_MUTS))
def test_door_negative_control_without_the_executor_check_the_same_change_is_posted(monkeypatch, tmp_path, mut):
    """NEGATIVE CONTROL: with the executor's check off, the same order IS POSTed after the same change. A
    POST-stage check that always passes would therefore fail the test above."""
    st = _state_run(monkeypatch, tmp_path, STATE_MUTS[mut], False)
    assert _first_two(st) == ["/v1/order/preview", "/v1/orders"]


def test_door_a_clock_past_270_s_during_the_preview_stops_the_post(monkeypatch, tmp_path):
    st = _state_run(monkeypatch, tmp_path, s_clock_past_270, True)
    assert _first_two(st)[0] == "/v1/order/preview" and _first_two(st)[1:] != ["/v1/orders"]


def test_door_a_post_stage_check_that_always_refuses_sends_no_order_at_all(monkeypatch, tmp_path):
    """The other direction: a POST-stage check that refuses everything is visible too (no order is POSTed and
    the admission grade for the scenario fails), so neither 'always pass' nor 'always refuse' stays green."""
    st = {}
    install(monkeypatch, st)
    real = X.Btc5mExecutor._independent_final_fault                                       # noqa: SLF001
    monkeypatch.setattr(X.Btc5mExecutor, "_independent_final_fault",
                        lambda self, stage, *a, **k: "FINAL_TEST_REFUSAL" if stage == "POST"
                        else real(self, stage, *a, **k))
    r = window(T.env(), tmp_path)
    assert "/v1/orders" not in paths(st) and "/v1/order/preview" in paths(st)
    assert r["orders"] == [] and "SUBMIT_UNCERTAIN" not in r["refused_all"]
    assert IA.SCENARIOS["ia_single_reversal"]["verdict"](r, dict(IFA._limits(IFA.lane_env(T.env())),   # noqa: SLF001
                                                                 pin=IA.DEFAULT_PIN))


# ============================================================== 2. the transport's own refusal is a local veto

def test_the_transports_own_refusal_is_a_presend_abort_not_an_uncertain_order(monkeypatch, tmp_path):
    """The transport object is for ANOTHER window than the executor's market (a rollover race). Its own gate
    refuses before the preview: nothing reached HTTP, the row is closed as an attempt given up before the
    POST, nothing is left uncertain and the grades hold."""
    st = {}
    install(monkeypatch, st, slug=OTHER_WINDOW)
    r = window(T.env(), tmp_path)
    assert st["wire"] == [] and st["exc"]
    assert all(e == "FinalRefused:PREVIEW:FINAL_MARKET_MISMATCH" for e in st["exc"]), st["exc"]
    assert "SUBMIT_UNCERTAIN" not in r["refused_all"]
    assert any(x == "ORDER_CHECK:PREVIEW:FINAL_MARKET_MISMATCH" for x in r["refused_all"]), r["refused_all"][:6]
    assert r["orders"] == [] and grades(r, T.env()) == []
    rows = [o for o in st["ex"]._ledger["orders"].values()]                                # noqa: SLF001
    assert rows and all(o.get("presend_abort") and o["state"] == X.CANCELLED
                        and not o.get("uncertain_reason") for o in rows)
    # bounded like every attempt given up before the POST
    assert len(rows) <= 2 * X.WINDOW_ABORT_LIMIT


@pytest.mark.parametrize("label,factory,attempted", [
    # the same words from anything that is not the gate's own exception type stay uncertain
    ("same text, another type", lambda: RuntimeError("PREVIEW:FINAL_MARKET_MISMATCH"), False),
    ("a subclass", lambda: type("Sub", (PT.FinalRefused,), {})("PREVIEW:FINAL_MARKET_MISMATCH"), False),
    # the gate's type AFTER an order POST was attempted proves nothing
    ("after the POST was attempted", lambda: PT.FinalRefused("POST:FINAL_MARKET_MISMATCH"), True),
])
def test_negative_control_anything_else_from_the_transport_stays_uncertain(monkeypatch, tmp_path, label,
                                                                           factory, attempted):
    st = {}
    install(monkeypatch, st, raise_instead=factory, post_attempted=attempted)
    try:
        r = window(T.env(), tmp_path)
    except BaseException:                                                                 # noqa: BLE001
        r = None
    rows = list(st["ex"]._ledger["orders"].values())                                      # noqa: SLF001
    assert rows and rows[0].get("uncertain_reason") and not rows[0].get("presend_abort"), label
    assert r is None or "SUBMIT_UNCERTAIN" in r["refused_all"]


# ============================================================== 3. a research variant is offline-only

@pytest.mark.parametrize("cap,act", TF.VARIANTS)
def test_a_variant_as_the_package_tool_builds_it_is_refused_at_arming_and_on_every_step(cap, act):
    env = IFA.lane_env(TF.package_env(cap, act))
    assert X.INDEPENDENT_RESEARCH_OFFLINE_ENV not in TF.package_env(cap, act)
    for arming in (True, False):
        assert str(X.inventory_first_fault(env, arming=arming)).endswith(":" + OFFLINE)
    marked = IFA.lane_env(TF.variant_env(cap, act))
    assert marked[X.INDEPENDENT_RESEARCH_OFFLINE_ENV] == "cap%d_ret%s" % (cap, act)
    for arming in (True, False):
        assert X.inventory_first_fault(marked, arming=arming) is None
    # the mark must name THIS variant, as text
    for wrong in ("1", "ON", "cap4_ret0", "cap%d_ret%s " % (cap, act), "CAP%d_RET%s" % (cap, act),
                  "cap%d_ret%s" % (30 if cap != 30 else 12, act)):
        for arming in (True, False):
            assert str(X.inventory_first_fault(dict(marked, **{X.INDEPENDENT_RESEARCH_OFFLINE_ENV: wrong}),
                                               arming=arming)).endswith(":" + OFFLINE), wrong


def test_the_default_package_is_refused_with_the_offline_mark_and_runs_without_it():
    env = IFA.lane_env(TF.package_env(4, "0"))
    assert X.inventory_first_fault(env, arming=True) is None and X.inventory_first_fault(env) is None
    for mark in ("cap4_ret0", "1", "cap12_ret0"):
        got = X.inventory_first_fault(dict(env, **{X.INDEPENDENT_RESEARCH_OFFLINE_ENV: mark}), arming=True)
        assert str(got).endswith(":INDEPENDENT_RESEARCH_OFFLINE_MARK_ON_THE_DEFAULT"), mark


@pytest.mark.parametrize("cap,act", [(12, "0.05"), (30, "0.10"), (4, "0.05")])
def test_the_package_tool_reports_a_variant_not_ok_and_never_writes_the_mark(cap, act):
    rc, out = TF._run(list(TF.args()) + TF._flags(cap, act))                              # noqa: SLF001
    doc = json.loads(out)
    assert rc == 2 and doc["validation"]["ok"] is False
    assert [f[-1].split(":")[-1] for f in doc["validation"]["failures"]] == [OFFLINE]
    assert X.INDEPENDENT_RESEARCH_OFFLINE_ENV not in doc["arm_set"]
    assert X.INDEPENDENT_RESEARCH_OFFLINE_ENV not in json.dumps(doc["arm_set"])
    research = doc["independent_accumulation"]["research"]
    assert research["armable"] is False and research["runtime_refusal"] == OFFLINE
    text = json.dumps(doc)
    assert "NOT ARMABLE -- OFFLINE COMPARISON ONLY" in text
    # every other use of the tool's arm-set builder still refuses a variant outright
    with pytest.raises(ValueError, match=OFFLINE):
        P.arm_set(dict(doc["arm_set"]), {})


def test_a_variant_as_built_does_nothing_in_the_production_session(tmp_path):
    """End to end: the arm set from the research flags, carried into the simulated production Session."""
    r = window(TF.package_env(12, "0.05"), tmp_path)
    assert r.get("preflight") == "FAILED" and r.get("transport_armed") is not True
    assert any(OFFLINE in str(x) for x in r.get("preflight_failed") or [])
    assert not r.get("orders")


@pytest.mark.parametrize("cap,act", [(12, "0"), (20, "0.05"), (30, "0.10"), (4, "0.10")])
def test_a_marked_variant_sends_nothing_through_the_real_transport(monkeypatch, tmp_path, cap, act):
    """With the offline mark the variant runs on the simulated venue -- and the REAL transport, in the same
    process, hands nothing to HTTP: neither a preview nor an order. Each refusal is a pre-send abort."""
    st = {}
    install(monkeypatch, st)
    r = window(TF.variant_env(cap, act), tmp_path)
    assert r.get("preflight") == "PASSED"
    assert st["wire"] == [] and st["exc"]
    assert set(st["exc"]) == {"FinalRefused:PREVIEW:RESEARCH_OFFLINE_SIMULATION_SENDS_NOTHING"}
    assert r["orders"] == [] and "SUBMIT_UNCERTAIN" not in r["refused_all"]


def test_the_transport_refuses_a_variant_by_its_own_reading_of_the_settings(monkeypatch):
    """Independent of the executor and of the mark: the independent mode with a cap that is not plainly 1..4,
    or with a retention activation in the seed, sends nothing."""
    assert OB.FINAL_OFFLINE_ENV == X.INDEPENDENT_RESEARCH_OFFLINE_ENV == IA.OFFLINE_MARK
    assert OB.FINAL_CAP_ENV == X.WINDOW_ORDER_CAP_ENV and OB.FINAL_RESEARCH_SEED_KEY == TF.WW.RETAIN_FROM_KEY
    seed = {"version": 1, "independent_v1": True}
    base = {OB.FINAL_ENV: "ON", OB.FINAL_PARAMS_ENV: json.dumps(seed), OB.FINAL_CAP_ENV: "4"}
    assert OB.research_offline_fault(base) is None
    for cap in ("1", "2", "3"):
        assert OB.research_offline_fault(dict(base, **{OB.FINAL_CAP_ENV: cap})) is None
    for cap in ("12", "20", "30", "5", "04", "", "4.0", "x"):
        assert OB.research_offline_fault(dict(base, **{OB.FINAL_CAP_ENV: cap})) == "RESEARCH_VARIANT_OFFLINE_ONLY"
    act = dict(base, **{OB.FINAL_PARAMS_ENV: json.dumps(dict(seed, retain_from_usd=0.05))})
    assert OB.research_offline_fault(act) == "RESEARCH_VARIANT_OFFLINE_ONLY"
    assert OB.research_offline_fault(dict(base, **{OB.FINAL_OFFLINE_ENV: "cap12_ret0"})) \
        == "RESEARCH_OFFLINE_SIMULATION_SENDS_NOTHING"
    # another lane (the selector off) is untouched by the cap, and still stopped by the mark
    assert OB.research_offline_fault({OB.FINAL_CAP_ENV: "30"}) is None
    assert OB.research_offline_fault({OB.FINAL_OFFLINE_ENV: "x"}) == "RESEARCH_OFFLINE_SIMULATION_SENDS_NOTHING"
    # on the wire: an executor check that passes everything does not help a variant
    for k, v in act.items():
        monkeypatch.setenv(k, v)
    wire, why = TF._try(TF._intent(), lambda *a: None)                                    # noqa: SLF001
    assert why == "PREVIEW:RESEARCH_VARIANT_OFFLINE_ONLY" and wire.calls == []
    monkeypatch.setenv(OB.FINAL_PARAMS_ENV, json.dumps(seed))                             # the default: sent
    monkeypatch.setenv(OB.FINAL_CAP_ENV, "4")
    wire, why = TF._try(TF._intent(), lambda *a: None)                                    # noqa: SLF001
    assert why is None and wire.count("/v1/orders") == 1


# ============================================================== 4. no cancel count in the grant

def test_the_grant_states_no_cancel_count_and_the_summary_calls_the_arithmetic_what_it_is():
    assert "cancels_per_window" not in X.INDEPENDENT_RESEARCH_KEYS
    for cap, act in ((12, "0"), (30, "0.10")):
        doc = TF._doc(cap, act)                                                           # noqa: SLF001
        for key in IA.PIN_DOCS:
            pin = json.loads(doc["arm_set"][key])[IA.PIN_FIELD]
            assert not any("cancel" in k or "write_calls" in k for k in pin), sorted(pin)
        text = json.dumps(doc)
        assert "NOT bounded by a counter" in text and "Clean-window arithmetic only, not a limit" in text
        assert "cancels, " not in text and "at their bound" not in text
        d = doc["independent_accumulation"]["research"]["derived_per_window"]
        assert "cancels_per_window" not in d and "write_calls_per_window" not in d
        assert d["clean_window_cancels"] == cap + 6 and "NOT BOUNDED" in d["cancel_requests"]
    assert "CANCEL CALLS ARE NOT BOUNDED BY ANY COUNTER" in X.independent_derived.__doc__


def _cancel_failing(env, tmp_path, path):
    """One window with the venue's cancel raising HTTP 503 on every call."""
    cnt = {"n": 0}
    real = IFA.run

    def wrapped(e, name, p, **k):
        b0 = k.get("before")

        def before(sim, t, op):
            if not getattr(sim.venue.cancel, "_failing", False):
                def cancel(*a, **kk):
                    cnt["n"] += 1
                    raise RuntimeError("HTTP 503 cancel unavailable")
                cancel._failing = True                                                    # noqa: SLF001
                sim.venue.cancel = cancel
            if b0:
                b0(sim, t, op)
        k["before"] = before
        return real(e, name, p, **k)
    IA.IFA.run = wrapped
    try:
        r = IA.run(IFA.lane_env(env), "cancel_failing", path, workdir=str(tmp_path))
    finally:
        IA.IFA.run = real
    return r, cnt["n"]


def test_cancel_requests_are_not_bounded_and_never_withheld_at_the_default_cap(tmp_path):
    """Why no cancel count is a limit: with the cancel endpoint failing throughout, the DEFAULT configuration
    asks again and again (paced 5 s, 10 s, then every 20 s, once at once after the error and once at each
    deadline: far above one request per sent order), and must: an exact-id cancel is never withheld or
    abandoned. The position limits hold throughout."""
    r, n = _cancel_failing(T.env(), tmp_path, IA.lin([(0, .50), (5, .50), (13, .47), (251, .47), (254, .45),
                                                      (300, .45)]))
    sends = len(r["orders"])
    # the 0.05 add (sent 255 s) is cancelled from 260 s: 260 (twice: the one immediate retry), 265, 270,
    # 290, 300, 320, 340, 360 s
    assert sends == 2 and n == 9 > sends
    log = [l for l in r["if"]["log"] if l["wc"].get("ok")]
    assert max(l["vopen"] for l in r["if"]["log"]) <= 1
    assert min(l["wc"]["worst"] for l in log) >= D("-0.10")


# ============================================================== 5. the per-step pin check and the grant

def test_a_grant_that_states_a_variant_is_checked_on_every_step_when_the_lane_runs_the_default():
    env = IFA.lane_env(TF.package_env(30, "0.10"))
    env[X.WINDOW_ORDER_CAP_ENV] = "4"
    seed = json.loads(env[OB.FINAL_PARAMS_ENV])
    seed.pop(TF.WW.RETAIN_FROM_KEY)
    env[OB.FINAL_PARAMS_ENV] = json.dumps(seed)
    assert X.independent_grant_states_research(env) is True
    for arming in (True, False):
        got = str(X.inventory_first_fault(env, arming=arming))
        assert "INDEPENDENT_GRANT_NOT_PINNED" in got or "NOT_PINNED" in got, got
    # the default package: no research key in either document, no per-step pin check, nothing changed
    assert X.independent_grant_states_research(IFA.lane_env(TF.package_env(4, "0"))) is False
    # one document only is enough to run the check
    one = IFA.lane_env(TF.package_env(4, "0"))
    one[IA.PIN_DOCS[0]] = env[IA.PIN_DOCS[0]]
    assert X.inventory_first_fault(one) is not None


# ============================================================== 6. what the final check does not enforce

def test_the_price_rule_is_at_most_one_tick_under_the_bid_and_a_deeper_bid_is_allowed(tmp_path):
    """Stated as it is enforced: at most the bid minus one tick, strictly below the ask. A far deeper price
    is sent (a consistent post-only BUY); a price joining the bid is refused. No exact distance is checked."""
    env = IFA.lane_env(T.env())
    deep = IA.final_case(env, dict(name="deep_price", mut=lambda o, c: dict(o, price=D("0.01"))), str(tmp_path / "a"))
    assert deep["done"] and deep["sent"] == 1 and not deep["refused"]
    join = IA.final_case(env, dict(name="joins_bid", mut=lambda o, c: dict(o, price=c["bid"][o["side"]])),
                         str(tmp_path / "b"))
    assert join["done"] and join["sent"] == 0
    doc = X.Btc5mExecutor._independent_final_fault.__doc__                                # noqa: SLF001
    assert "AT MOST its side's bid minus one tick" in doc and "NO BOOK IS READ AGAIN AFTER THE PREVIEW" in doc


@pytest.mark.parametrize("cap", [4, 30])
def test_a_venue_that_rejects_every_order_is_sent_two_then_no_new_risk_whatever_the_cap(tmp_path, cap):
    """WAS: no back-off on venue rejections; the window cap was the only stop (4 consecutive rejected sends
    by default, 30 at cap 30). NOW: the rejection backoff. Two orders, at least 10 s apart, then no new
    risk in that window, whatever the cap. No inventory results and no limit is touched. The variant
    summary says so."""
    env = TF.variant_env(cap, "0")
    r = IA.run(IFA.lane_env(env), "reject_all", IA.lin([(0, .5), (300, .5)]), workdir=str(tmp_path), reject=99)
    # (the 5 s rejection is read at the 10 s step; ten seconds from then)
    assert [o["t"] for o in r["orders"]] == [5.0, 20.0] and r["if"]["rejected"] == 2
    assert sum(r["if"]["qty"].values()) == 0 and grades(r, env) == []
    if cap > 4:
        assert "consecutive rejected orders" in json.dumps(TF._doc(cap, "0"))             # noqa: SLF001


# ============================================================== 7. the comparison harness says what it is

def test_the_harness_states_that_the_seeded_ranking_is_a_contract_count_by_construction():
    doc = ECON.__doc__
    assert "CONTRACT-COUNT RANKING BY CONSTRUCTION" in doc and "NOT EVIDENCE ON PROFITABILITY" in doc
    assert "Two volatilities so that" not in doc and "volatility cancels" in doc.lower()
    assert "MUST NOT BE AVERAGED" in doc
    for k in (None, "0.002", "0.01", "bps100"):
        assert k in ECON.FEE_LABEL
    assert "unverified" in ECON.FEE_LABEL[None] and "no per-execution commission" in ECON.FEE_LABEL[None]
    assert "SENSITIVITY" in ECON.FEE_LABEL["bps100"] and "not a venue fee" in ECON.FEE_LABEL["bps100"]


def test_the_model_expected_net_is_the_fill_edge_and_is_never_positive_on_a_through_fill():
    """On the seeded martingale the expected net of a window is the sum over fills of
    quantity x (model probability at the fill poll - fill price). A THROUGH fill happens only at or through
    the ask, so that term is never positive: more contracts can only lower the expectation."""
    for cap, act in ((4, "0"), (30, "0.10")):
        row = ECON.run_job((cap, act, "seeded", 3, None, "THROUGH", 5))
        assert "error" not in row and row["grades"] == []
        assert D(row["model_expected"]) <= 0
        assert row["fills"] == 0 or D(row["model_expected"]) < 0
        assert D(row["end_unmatched"]) == abs(D(row["up"]) - D(row["down"])) <= D("0.20")
    named = ECON.run_job((4, "0", "named", "trend_down", None, "THROUGH", 5))
    assert named["path_points_to"] == "DOWN" and "model_expected" not in named
    assert ECON.run_job((4, "0", "named", "slow_reversal", None, "THROUGH", 5))["path_points_to"] == "UP"


def test_the_fine_grid_is_the_same_model_polled_more_often():
    coarse, sc = ECON.seeded_path(7, 5)
    fine, sf = ECON.seeded_path(7, 1)
    assert sc in ("0", "1") and sf in ("0", "1")
    assert all(D("0.02") <= fine(t)["bid"] < fine(t)["ask"] <= D("0.98") for t in range(0, 300))
    # the fine path changes within a 5 s step; the coarse one does not
    assert any(fine(t) != fine(t + 1) for t in range(0, 4))
    assert all(coarse(t) == coarse(5 * (t // 5)) for t in range(0, 300))
    assert ECON.STEP_S == {5: 5.0, 1: 1.0}
