"""INDEPENDENT ACCUMULATION V1: the final maker validator, the research parameters and the comparison harness.

Offline. Every run is a SCRIPTED SIMULATION on the simulated venue or on a recording HTTP double; nothing here
is a trading result and nothing reaches a network.

  * the final validator: a malformed order (conflicting post-only flags, a wrong side or market, a zero,
    off-grid, over-clip or below-minimum quantity, a price not under the bid, an add on the heavy side, a
    durable row whose remaining quantity is zero or differs) reaches neither the preview nor the POST, at
    the executor (`IA.final_validator`, grade G17) and at the real transport's own door. Each case has a
    NEGATIVE CONTROL: with the validator switched off the same order reaches the transport / the wire.
  * the research parameters: an order cap in {4, 12, 20, 30} and a retention activation in {0, 0.05, 0.10},
    explicit, validated, grant-pinned; anything else refused by name; the default package byte-for-byte the
    one the signed 94437d0a0 builds; every allowed configuration graded by the strategy's admission set.
  * the comparison harness (tests/l5_btc5m_independent_economics.py): deterministic, same paths for every
    configuration, labelled SIMULATED.
"""
import contextlib
import copy
import functools
import hashlib
import io
import itertools
import json
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_admission_preflight as PF
from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_execution as X
from src import l5_btc5m_hard_expiry as HX
from src import l5_btc5m_inventory_first as IF
from src import l5_btc5m_winwin_seed as WW
from src import l5_order_body as OB
from src import l5_pmus_transport as PT
from tests import l5_btc5m_independent_admission as IA
from tests import l5_btc5m_independent_economics as ECON
from tests import l5_btc5m_inventory_first_admission as IFA
from tests import test_l5_btc5m_execution as T5
from tests import test_l5_btc5m_independent_admission as T
from tests.test_l5_btc5m_independent import args

#: sha256 of the package document the SIGNED 94437d0a0 prints for the default arguments, with the tool's
#: random nonces replaced by a counter (recorded from that commit's own code before any change here)
HEAD_DEFAULT_SHA256 = "a82358cbd4fbd9bb81cd34baa1d7f74330b98a7b1191177bc3f02b2e2bf91dea"
HEAD_DEFAULT_BYTES = 20793
VARIANTS = [c for c in ECON.CONFIGS if c != ECON.BASELINE]


def _run(argv, capture=True):
    buf = io.StringIO()
    P.set_stage(None)
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            try:
                rc = P.main(list(argv))
            except SystemExit as exc:
                rc = exc.code
    finally:
        P.set_stage(None)
    # a refusal leaves through SystemExit with its named reason: returned with whatever was printed
    return rc, buf.getvalue() + (rc if isinstance(rc, str) else "")


def _flags(cap, act):
    return (([] if cap == 4 else [P.RESEARCH_CAP_OPTION, str(cap)])
            + ([] if act == "0" else [P.RESEARCH_RETAIN_OPTION, act]))


@functools.lru_cache(maxsize=None)
def _doc(cap, act):
    rc, out = _run(list(args()) + _flags(cap, act))
    doc = json.loads(out)
    if (cap, act) == ECON.BASELINE:
        assert rc == 0 and doc["validation"] == {"ok": True, "failures": []}, doc["validation"]
    else:
        # A RESEARCH VARIANT IS NOT AN ARMABLE PACKAGE: the tool's own validation fails, on exactly this
        fails = doc["validation"]["failures"]
        assert rc == 2 and doc["validation"]["ok"] is False and len(fails) == 1, doc["validation"]
        assert fails[0][-1].endswith(X.INDEPENDENT_RESEARCH_OFFLINE_ONLY), fails
    return doc


def package_env(cap, act):
    """The arm set exactly as the package tool prints it (no offline mark)."""
    return copy.deepcopy(_doc(cap, act)["arm_set"])


def variant_env(cap, act):
    """The settings the OFFLINE SIMULATION runs: the package's arm set and, for a research variant, the
    offline-simulation mark that the service requires and that makes the real transport send nothing."""
    return IA.offline_marked(package_env(cap, act))


# ============================================================== 1. the pure rule set on intent and body

def _good(side="UP", price="0.45", qty="0.10"):
    intent = {"market": "m-1", "side": side, "action": "BUY", "price": D(price), "qty": D(qty),
              "mode": "MAKER", "post_only": True, "intent": "BUY"}
    return intent, OB.from_intent(intent, "m-1")


def test_final_fault_accepts_the_orders_the_lane_sends():
    for side in ("UP", "DOWN"):
        intent, body = _good(side)
        assert OB.final_fault(intent, body, "m-1") is None
    intent, body = _good("DOWN", "0.07", "0.05")
    assert body["outcomeSide"] == "OUTCOME_SIDE_NO" and body["price"]["value"] == "0.93"
    assert OB.final_fault(intent, body, "m-1") is None


@pytest.mark.parametrize("change,want", [
    (dict(post_only=False), "FINAL_POST_ONLY_NOT_TRUE"),
    (dict(post_only="true"), "FINAL_POST_ONLY_NOT_TRUE"),
    (dict(post_only=1), "FINAL_POST_ONLY_NOT_TRUE"),
    (dict(post_only=None), "FINAL_POST_ONLY_NOT_TRUE"),
    (dict(mode="TAKER"), "FINAL_POST_ONLY_CONFLICT:mode"),
    (dict(mode="maker"), "FINAL_POST_ONLY_CONFLICT:mode"),
    (dict(participateDontInitiate=False), "FINAL_POST_ONLY_CONFLICT:participateDontInitiate"),
    (dict(tif="TIME_IN_FORCE_FILL_OR_KILL"), "FINAL_POST_ONLY_CONFLICT:tif"),
    (dict(btc5m_first_check_ioc=True), "FINAL_POST_ONLY_CONFLICT:btc5m_first_check_ioc"),
    (dict(slippage_ticks=2), "FINAL_POST_ONLY_CONFLICT:slippage_ticks"),
    (dict(action="SELL"), "FINAL_NOT_BUY"),
    (dict(intent="SELL"), "FINAL_NOT_BUY"),
    (dict(side="up"), "FINAL_SIDE_UNREADABLE"),
    (dict(side="YES"), "FINAL_SIDE_UNREADABLE"),
    (dict(side="NO"), "FINAL_SIDE_UNREADABLE"),
    (dict(side=None), "FINAL_SIDE_UNREADABLE"),
    (dict(side="DOWN"), "FINAL_SIDE_MISMATCH"),
    (dict(market="m-2"), "FINAL_MARKET_MISMATCH"),
    (dict(price=D("0")), "FINAL_PRICE_OFF_GRID"),
    (dict(price=D("1")), "FINAL_PRICE_OFF_GRID"),
    (dict(price=D("1.5")), "FINAL_PRICE_OFF_GRID"),
    (dict(price=D("0.455")), "FINAL_PRICE_OFF_GRID"),
    (dict(price=D("NaN")), "FINAL_PRICE_OFF_GRID"),
    (dict(price=0.45), "FINAL_PRICE_OFF_GRID"),
    (dict(price=D("0.46")), "FINAL_PRICE_MISMATCH"),
    (dict(qty=D("0")), "FINAL_QTY_OFF_GRID_OR_BELOW_MIN"),
    (dict(qty=D("-0.10")), "FINAL_QTY_OFF_GRID_OR_BELOW_MIN"),
    (dict(qty=D("0.001")), "FINAL_QTY_OFF_GRID_OR_BELOW_MIN"),
    (dict(qty=D("0.005")), "FINAL_QTY_OFF_GRID_OR_BELOW_MIN"),
    (dict(qty=D("0.015")), "FINAL_QTY_OFF_GRID_OR_BELOW_MIN"),
    (dict(qty=D("0.105")), "FINAL_QTY_OFF_GRID_OR_BELOW_MIN"),
    (dict(qty=D("NaN")), "FINAL_QTY_OFF_GRID_OR_BELOW_MIN"),
    (dict(qty=0.1), "FINAL_QTY_OFF_GRID_OR_BELOW_MIN"),
    (dict(qty=True), "FINAL_QTY_OFF_GRID_OR_BELOW_MIN"),
    (dict(qty=D("0.20")), "FINAL_QTY_MISMATCH"),
])
def test_final_fault_names_an_intent_that_disagrees_with_itself_or_with_the_body(change, want):
    """The body is the one built from the GOOD intent: the changed intent is what the caller says it asked
    for. Every disagreement is named."""
    intent, body = _good()
    assert OB.final_fault(dict(intent, **change), body, "m-1") == want


@pytest.mark.parametrize("change,want", [
    (dict(participateDontInitiate=False), "FINAL_POST_ONLY_CONFLICT:participateDontInitiate"),
    (dict(participateDontInitiate="true"), "FINAL_POST_ONLY_CONFLICT:participateDontInitiate"),
    (dict(tif="TIME_IN_FORCE_IMMEDIATE_OR_CANCEL"), "FINAL_POST_ONLY_CONFLICT:tif"),
    (dict(slippageTolerance={"ticks": 1}), "FINAL_POST_ONLY_CONFLICT:slippageTolerance"),
    (dict(action="ORDER_ACTION_SELL"), "FINAL_NOT_BUY"),
    (dict(type="ORDER_TYPE_MARKET"), "FINAL_NOT_LIMIT"),
    (dict(outcomeSide="OUTCOME_SIDE_NO"), "FINAL_SIDE_MISMATCH"),
    (dict(marketSlug="m-2"), "FINAL_MARKET_MISMATCH"),
    (dict(price={"value": "0.46", "currency": "USD"}), "FINAL_PRICE_MISMATCH"),
    (dict(price="0.45"), "FINAL_PRICE_MISMATCH"),
    (dict(quantity=0), "FINAL_QTY_MISMATCH"),
    (dict(quantity=0.2), "FINAL_QTY_MISMATCH"),
    (dict(quantity="0.10"), "FINAL_QTY_MISMATCH"),
    (dict(quantity=float("nan")), "FINAL_QTY_MISMATCH"),
    (dict(clientOrderId="x"), "FINAL_BODY_FIELDS"),
])
def test_final_fault_names_a_body_that_is_not_the_intent(change, want):
    intent, body = _good()
    assert OB.final_fault(intent, dict(body, **change), "m-1") == want


def test_final_fault_refuses_what_it_cannot_read():
    intent, body = _good()
    assert OB.final_fault(None, body, "m-1") == "FINAL_ORDER_UNREADABLE"
    assert OB.final_fault(intent, None, "m-1") == "FINAL_ORDER_UNREADABLE"
    assert OB.final_fault(intent, body, None) == "FINAL_MARKET_MISMATCH"
    assert OB.final_fault(intent, body, "m-2") == "FINAL_MARKET_MISMATCH"


def test_the_shared_serializer_still_takes_the_wire_flag_from_mode_alone():
    """WHY the validator exists (and the negative control of the rule set): the serializer every lane shares
    is unchanged, and it builds a NON post-only body from an intent that says post_only True."""
    intent, _ = _good()
    body = OB.from_intent(dict(intent, mode="TAKER"), "m-1")
    assert body["participateDontInitiate"] is False
    assert OB.from_intent(dict(intent, side="YES"), "m-1")["outcomeSide"] == "OUTCOME_SIDE_YES"
    assert OB.maker_final_required({OB.FINAL_ENV: "ON", OB.FINAL_PARAMS_ENV: '{"independent_v1": true}'})
    assert not OB.maker_final_required({OB.FINAL_ENV: "ON", OB.FINAL_PARAMS_ENV: '{"version": 1}'})
    assert not OB.maker_final_required({OB.FINAL_PARAMS_ENV: '{"independent_v1": true}'})


# ============================================================== 2. the real transport's own door

MARKET = "cpc-btc-updown-5m-2026-12-01-1200z"


class Wire:
    """A recording HTTP double: every request the transport hands to HTTP is listed."""

    def __init__(self, on_preview=None):
        self.calls, self.on_preview = [], on_preview

    def request(self, method, path, body, base):
        self.calls.append((path, json.loads(json.dumps(body, default=str))))
        if path == "/v1/order/preview":
            echo = {"order": dict(body["request"])}
            if self.on_preview:
                self.on_preview(body["request"])
            return echo
        return {"orderId": "wire-1"}

    def count(self, path):
        return sum(1 for p, _ in self.calls if p == path)


def _transport(wire):
    t = PT.PmusTransport(market_slug=MARKET, series="BTC5M", http=wire, limiter=PT.RateLimiter(),
                         now_fn=lambda: None)
    t.armed = True
    return t


def _intent(**kw):
    return dict({"market": MARKET, "side": "UP", "action": "BUY", "price": D("0.45"), "qty": D("0.10"),
                 "mode": "MAKER", "post_only": True, "intent": "BUY"}, **kw)


@contextlib.contextmanager
def _hooks(final=None, order=lambda *a, **k: None):
    """The executor's two hooks for one send (the hard-expiry attempt is absent: now_fn answers None)."""
    tokens = [(HX.ORDER_CHECK, HX.ORDER_CHECK.set(order))]
    if final is not None:
        tokens.append((HX.FINAL_CHECK, HX.FINAL_CHECK.set(final)))
    try:
        yield
    finally:
        for var, tok in reversed(tokens):
            var.reset(tok)


def _independent(monkeypatch):
    monkeypatch.setenv(OB.FINAL_ENV, "ON")
    monkeypatch.setenv(OB.FINAL_PARAMS_ENV, json.dumps({"version": 1, "independent_v1": True}))
    monkeypatch.setenv(OB.FINAL_CAP_ENV, "4")               # the default package's cap (a variant sends nothing)
    monkeypatch.delenv(OB.FINAL_OFFLINE_ENV, raising=False)


def _legacy(monkeypatch):
    monkeypatch.delenv(OB.FINAL_ENV, raising=False)
    monkeypatch.delenv(OB.FINAL_PARAMS_ENV, raising=False)


def test_wire_a_good_order_is_previewed_and_posted_once_with_the_validator_on(monkeypatch):
    _independent(monkeypatch)
    wire, seen = Wire(), []
    with _hooks(final=lambda stage, intent, body: seen.append((stage, dict(body)))):
        _transport(wire).submit(_intent())
    assert [p for p, _ in wire.calls] == ["/v1/order/preview", "/v1/orders"]
    assert [s for s, _ in seen] == ["PREVIEW", "POST"] and seen[0][1] == seen[1][1]     # the EXACT body, twice
    assert wire.calls[1][1]["participateDontInitiate"] is True


WIRE_CASES = [
    (dict(mode="TAKER"), "PREVIEW:FINAL_POST_ONLY_CONFLICT:mode"),
    (dict(post_only=False), "PREVIEW:FINAL_POST_ONLY_NOT_TRUE"),
    (dict(participateDontInitiate=False), "PREVIEW:FINAL_POST_ONLY_CONFLICT:participateDontInitiate"),
    (dict(side="YES"), "PREVIEW:FINAL_SIDE_UNREADABLE"),
    (dict(side="NO"), "PREVIEW:FINAL_SIDE_UNREADABLE"),
    (dict(side="up"), "PREVIEW:FINAL_SIDE_UNREADABLE"),
    (dict(action="SELL"), "PREVIEW:FINAL_NOT_BUY"),
    (dict(qty=D("0.001")), "PREVIEW:FINAL_QTY_OFF_GRID_OR_BELOW_MIN"),
    (dict(qty=D("0.015")), "PREVIEW:FINAL_QTY_OFF_GRID_OR_BELOW_MIN"),
    (dict(qty=0.1), "PREVIEW:FINAL_QTY_OFF_GRID_OR_BELOW_MIN"),
    (dict(price=D("0.455")), "PREVIEW:FINAL_PRICE_OFF_GRID"),
    (dict(price=D("1")), "PREVIEW:FINAL_PRICE_OFF_GRID"),
    (dict(market="cpc-btc-updown-5m-2030-01-01-0000z"), "PREVIEW:FINAL_MARKET_MISMATCH"),
]


def _try(intent, final):
    wire = Wire()
    with _hooks(final=final):
        try:
            _transport(wire).submit(intent)
            return wire, None
        except PT.FinalRefused as exc:
            return wire, str(exc)
        except Exception as exc:                                                          # noqa: BLE001
            return wire, "OTHER:%s:%s" % (type(exc).__name__, str(exc)[:60])


@pytest.mark.parametrize("change,want", WIRE_CASES)
def test_wire_a_malformed_order_reaches_neither_the_preview_nor_the_post(monkeypatch, change, want):
    """The transport's own layer (the executor's check passing): refused by name before the preview."""
    _independent(monkeypatch)
    wire, why = _try(_intent(**change), lambda *a: None)
    assert why == want and wire.calls == []


#: the cases the shared serializer and the transport's older rules let through to HTTP when the validator is
#: off (the others are stopped earlier by an older rule: they are graded on the refusal alone)
WIRE_CONTROLS = [c for c, _ in WIRE_CASES if set(c) & {"mode", "participateDontInitiate", "action"} or c.get("side") == "YES"
                 or c.get("qty") == D("0.001") or c.get("price") == D("0.455")]


@pytest.mark.parametrize("change", WIRE_CONTROLS)
def test_wire_negative_control_without_the_validator_the_same_order_reaches_http(monkeypatch, change):
    """NEGATIVE CONTROL: the legacy environment and no executor check installed -> the same intent is handed
    to HTTP (the preview at least). This is the defect; the validator is what stops it."""
    _legacy(monkeypatch)
    wire, why = _try(_intent(**change), None)
    assert wire.count("/v1/order/preview") == 1, why


def test_wire_the_independent_mode_refuses_a_send_no_executor_check_guards(monkeypatch):
    """A direct `submit` in the independent mode (no executor in front of it) sends nothing."""
    _independent(monkeypatch)
    wire, why = _try(_intent(), None)
    assert why == "PREVIEW:BTC5M_FINAL_CHECK_MISSING" and wire.calls == []
    _legacy(monkeypatch)                                                   # control: the gate is the cause
    wire, why = _try(_intent(), None)
    assert why is None and [p for p, _ in wire.calls] == ["/v1/order/preview", "/v1/orders"]


def test_wire_the_executor_check_refusing_at_the_post_stops_the_post(monkeypatch):
    """The second run, immediately before the POST: the preview went out, the order did not."""
    _independent(monkeypatch)

    def final(stage, intent, body):
        if stage == "POST":
            raise PT.FinalRefused("POST:FINAL_FRESH_BOOK_MISSING")
    wire, why = _try(_intent(), final)
    assert why == "POST:FINAL_FRESH_BOOK_MISSING"
    assert [p for p, _ in wire.calls] == ["/v1/order/preview"]


def test_wire_a_body_changed_after_the_preview_is_refused_at_the_post(monkeypatch):
    """The pure rules run again on the exact body about to be POSTed: a body that stopped being post-only
    after its preview is not sent."""
    _independent(monkeypatch)
    real = PT.PmusTransport._request                                                      # noqa: SLF001

    real_env = OB.preview_envelope

    def envelope(body):
        shared.append(body)                                      # the ONE body used for preview and POST
        return real_env(body)

    def request(self, method, path, body=None, *a, **kw):
        out = real(self, method, path, body, *a, **kw)
        if path == "/v1/order/preview":
            shared[-1]["participateDontInitiate"] = False        # altered after its preview
        return out
    shared = []
    monkeypatch.setattr(OB, "preview_envelope", envelope)
    monkeypatch.setattr(PT.PmusTransport, "_request", request)
    wire, why = _try(_intent(), lambda *a: None)
    assert why == "POST:FINAL_POST_ONLY_CONFLICT:participateDontInitiate"
    assert [p for p, _ in wire.calls] == ["/v1/order/preview"]
    # NEGATIVE CONTROL: the same altered body is POSTed when the validator is off
    _legacy(monkeypatch)
    wire, why = _try(_intent(), None)
    assert [p for p, _ in wire.calls] == ["/v1/order/preview", "/v1/orders"], why
    assert wire.calls[1][1]["participateDontInitiate"] is False


def test_wire_other_series_are_not_touched(monkeypatch):
    _independent(monkeypatch)
    t = PT.PmusTransport(market_slug=MARKET, series="BTC15M", http=Wire(), limiter=PT.RateLimiter(),
                         now_fn=lambda: None)
    assert PT._final_gate(t.series, MARKET, "PREVIEW", {"mode": "TAKER"}, {}) is None      # noqa: SLF001
    with pytest.raises(PT.FinalRefused):
        PT._final_gate("BTC5M", MARKET, "PREVIEW", {"mode": "TAKER"}, {})                  # noqa: SLF001


# ============================================================== 3. the executor: grade G17 and its controls

def test_g17_every_malformed_order_is_refused_by_name_and_nothing_reaches_the_transport(tmp_path):
    res = IA.final_validator(IFA.lane_env(T.env()), str(tmp_path))
    assert res["failures"] == [], res["failures"]
    rows = {r["case"]: r for r in res["line"]["cases"]}
    assert set(rows) == {c["name"] for c in IA.FINAL_CASES} and len(rows) == len(IA.FINAL_CASES) >= 30
    assert all(r["reached_transport"] == 0 for r in rows.values())
    controls = [r for r in rows.values() if "control_reached_transport" in r]
    assert len(controls) >= 15 and all(r["control_reached_transport"] == 1 for r in controls)
    for need in ("post_only_true_mode_taker", "post_only_true_tif_fill_or_kill", "post_only_true_ioc_marker",
                 "post_only_true_wire_flag_false", "action_sell_beside_buy", "market_key_of_another_window",
                 "add_on_the_heavy_side", "qty_above_the_clip", "qty_below_the_stated_venue_minimum",
                 "price_joining_the_bid", "row_remaining_zero", "row_remaining_differs"):
        assert "control_reached_transport" in rows[need], need


def test_g17_negative_control_the_grade_fails_when_the_validator_is_off(monkeypatch, tmp_path):
    """The grade itself has a negative control: with the validator answering None the malformed orders
    reach the transport and G17 says so, case by case."""
    monkeypatch.setattr(X.Btc5mExecutor, "_independent_final_fault", lambda self, *a, **k: None)
    names = ["post_only_true_mode_taker", "add_on_the_heavy_side", "qty_above_the_clip", "row_remaining_zero",
             "price_joining_the_bid"]
    res = IA.final_validator(IFA.lane_env(T.env()), str(tmp_path), only=names)
    for n in names:
        assert "G17_%s_REACHED_THE_TRANSPORT" % n in res["failures"], res["failures"]


def test_g17_fails_when_a_case_is_not_exercised(monkeypatch, tmp_path):
    monkeypatch.setattr(IA, "FINAL_CASES", [dict(IA.FINAL_CASES[3], when=lambda c, o: False)])
    res = IA.final_validator(IFA.lane_env(T.env()), str(tmp_path))
    assert any(f.endswith("_NOT_EXERCISED") for f in res["failures"]), res["failures"]


def test_g17_is_part_of_the_admission_set(tmp_path):
    src = IA.simulate.__code__.co_consts
    assert "ia_final_validator" in str(src)
    assert "G17" in IA.__doc__ or "G17" in open(IA.__file__).read()


def test_the_planner_handing_over_a_conflicting_order_sends_nothing(monkeypatch, tmp_path):
    """One level up: the PLANNER itself is made to return a conflicting proposal on every step. Nothing the
    run sends is anything but a consistent post-only buy."""
    real = IF.propose

    def propose(**kw):
        prop, tr = real(**kw)
        if prop is not None:
            prop = dict(prop, mode="TAKER", tif="TIME_IN_FORCE_FILL_OR_KILL")
        return prop, tr
    monkeypatch.setattr(IF, "propose", propose)
    sent = []
    real_submit = T5.Venue.submit
    monkeypatch.setattr(T5.Venue, "submit", lambda self, intent: (sent.append(dict(intent)),
                                                                   real_submit(self, intent))[1])
    res = IA.simulate(T.env(), workdir=str(tmp_path), only=["ia_single_reversal"], campaign=False)
    assert res["failures"] == [] and sent
    for intent in sent:
        # the step rebuilds the order from the proposal's side, price and quantity alone: the conflicting
        # fields never reach an intent, and each intent passed the final validator before it was sent
        assert intent["post_only"] is True and intent["mode"] == "MAKER" and intent["action"] == "BUY"
        assert "tif" not in intent and intent["side"] in ("UP", "DOWN"), intent
        assert OB.final_fault(intent, OB.from_intent(intent, intent["market"]), intent["market"]) is None


# ============================================================== 4. the research parameters

def _dump(argv, monkeypatch):
    n = itertools.count()
    monkeypatch.setattr(P.secrets, "token_hex", lambda k=4: ("%0" + str(2 * k) + "x") % next(n))
    rc, out = _run(argv)
    return rc, out


def test_the_default_package_is_byte_for_byte_the_signed_one(monkeypatch):
    """Flags absent: the document the tool prints is the one 94437d0a0 prints (nonces made deterministic)."""
    rc, out = _dump(list(args()), monkeypatch)
    assert rc == 0 and len(out.encode()) == HEAD_DEFAULT_BYTES
    assert hashlib.sha256(out.encode()).hexdigest() == HEAD_DEFAULT_SHA256


def test_the_default_grant_carries_no_research_key():
    doc = _doc(4, "0")
    arm = doc["arm_set"]
    for key in IA.PIN_DOCS:
        pin = json.loads(arm[key])[IA.PIN_FIELD]
        assert pin == X.INDEPENDENT_BOUNDS and "research_variant" not in pin
    assert WW.RETAIN_FROM_KEY not in json.loads(arm[OB.FINAL_PARAMS_ENV])
    assert "research" not in doc["independent_accumulation"]
    assert IA.pinned(IFA.lane_env(arm)) == IA.DEFAULT_PIN
    assert X.independent_bounds(4, "0") == X.INDEPENDENT_BOUNDS


@pytest.mark.parametrize("cap,act", VARIANTS)
def test_a_variant_is_explicit_pinned_in_both_grants_and_in_the_seed(cap, act):
    doc = _doc(cap, act)
    arm = doc["arm_set"]
    tot, rows = IA.PINNED_COUNTS[cap]
    for key in IA.PIN_DOCS:
        pin = json.loads(arm[key])[IA.PIN_FIELD]
        assert pin["risk_sends_per_window"] == cap and pin["total_sends_per_window"] == tot == cap + 6
        assert pin["ledger_rows_per_window"] == rows == pin["previews_per_window"] == tot + 12
        assert not any("cancel" in k for k in pin)      # no cancel count is stated: none is enforced
        assert pin["retention_from_usd"] == act and pin["research_variant"] == "cap%d_ret%s" % (cap, act)
        # every other pinned bound is the default's, unchanged
        for k, v in X.INDEPENDENT_BOUNDS.items():
            if k not in ("risk_sends_per_window", "total_sends_per_window"):
                assert pin[k] == v, k
    seed = json.loads(arm[OB.FINAL_PARAMS_ENV])
    assert (seed.get(WW.RETAIN_FROM_KEY) == float(act)) if act != "0" else (WW.RETAIN_FROM_KEY not in seed)
    assert arm[X.WINDOW_ORDER_CAP_ENV] == str(cap)
    research = doc["independent_accumulation"]["research"]
    d = research["derived_per_window"]
    assert d["clean_window_write_calls"] < d["transport_calls_per_window"] == 409 and d["ok"] is True
    assert d["clean_window_write_calls"] == rows + 2 * tot
    assert research["armable"] is False
    pin_env = IA.pinned(IFA.lane_env(arm))
    assert (pin_env["risk_sends"], pin_env["total_sends"], pin_env["rows"], str(pin_env["retain_from"])) == (
        cap, tot, rows, act if act != "0" else "0")
    # no dollar limit, clip, downside or cutoff differs from the default package's
    base = _doc(4, "0")["arm_set"]
    changed = {k for k in set(arm) | set(base) if arm.get(k) != base.get(k)}
    assert changed <= {X.WINDOW_ORDER_CAP_ENV, OB.FINAL_PARAMS_ENV, *IA.PIN_DOCS,
                       "L5_BTC5M_ACCUMULATION_DOC_SHA256", "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"}, sorted(changed)
    # the grant documents differ from the default's in the pinned mode field (and their identifiers) only
    for key in IA.PIN_DOCS:
        g1, g0 = json.loads(arm[key]), json.loads(base[key])
        diff = {k for k in set(g1) | set(g0) if g1.get(k) != g0.get(k)}
        assert IA.PIN_FIELD in diff
        for k in diff - {IA.PIN_FIELD}:
            assert not isinstance(g1.get(k), (int, float)) or isinstance(g1.get(k), bool), (key, k)
            assert all(w not in k.lower() for w in ("usd", "loss", "exposure", "notional", "qty", "cap")), (key, k)
    s0, s1 = json.loads(base[OB.FINAL_PARAMS_ENV]), dict(seed)
    s1.pop(WW.RETAIN_FROM_KEY, None)
    assert s0 == s1


def test_the_derived_bounds_per_cap_and_the_request_budget():
    der = {c: X.independent_derived(c) for c in X.INDEPENDENT_WINDOW_CAPS}
    assert {c: (d["total_sends_per_window"], d["ledger_rows_per_window"]) for c, d in der.items()} \
        == IA.PINNED_COUNTS
    assert [der[c]["clean_window_write_calls"] for c in (4, 12, 20, 30)] == [42, 66, 90, 120]
    assert all(d["previews_per_window"] == d["ledger_rows_per_window"]
               and d["clean_window_cancels"] == d["total_sends_per_window"] for d in der.values())
    for c in (4, 12, 20, 30):
        b = P.independent_request_budget(c)
        assert b["transport_calls_per_window"] == 409 == int(4 + 1.5 * 270) and b["ok"] is True
        assert b["clean_window_left_for_reads"] == 409 - b["clean_window_write_calls"] >= 289
        assert "NOT BOUNDED" in b["cancel_requests"]


@pytest.mark.parametrize("extra,why", [
    ([P.RESEARCH_CAP_OPTION, "13"], "must be one of 12, 20, 30"),
    ([P.RESEARCH_CAP_OPTION, "5"], "must be one of 12, 20, 30"),
    ([P.RESEARCH_CAP_OPTION, "31"], "must be one of 12, 20, 30"),
    ([P.RESEARCH_CAP_OPTION, "4"], "must be one of 12, 20, 30"),
    ([P.RESEARCH_CAP_OPTION, "12.0"], "must be one of 12, 20, 30"),
    ([P.RESEARCH_RETAIN_OPTION, "0.07"], "must be one of 0.05, 0.10"),
    ([P.RESEARCH_RETAIN_OPTION, "0.20"], "must be one of 0.05, 0.10"),
    ([P.RESEARCH_RETAIN_OPTION, "0"], "must be one of 0.05, 0.10"),
    ([P.RESEARCH_RETAIN_OPTION, "0.1"], "must be one of 0.05, 0.10"),
    ([P.RESEARCH_RETAIN_OPTION, "-0.05"], "must be one of 0.05, 0.10"),
])
def test_any_other_research_value_is_refused_by_name(extra, why):
    rc, out = _run(list(args()) + extra)
    assert rc not in (0, None) and P.INDEPENDENT_RESEARCH_REFUSAL in out and why in out, out[:300]
    assert '"arm_set"' not in out


def test_research_flags_need_the_independent_mode_and_exclude_the_plain_cap():
    plain = [a for a in args() if a != "--independent-v1"]
    rc, out = _run(plain + [P.RESEARCH_CAP_OPTION, "12"])
    assert rc not in (0, None) and "--independent-v1" in out and '"arm_set"' not in out
    with pytest.raises(SystemExit) as exc:                                     # the rule itself, by name
        P.independent_research("12", None, independent=False)
    assert str(exc.value.code) == P.INDEPENDENT_RESEARCH_REFUSAL + ":NEEDS:--independent-v1"
    assert P.independent_research(None, None, independent=False) == (4, "0")
    rc, out = _run(list(args()) + [P.RESEARCH_CAP_OPTION, "12", "--orders-per-window", "3"])
    assert rc not in (0, None) and P.INDEPENDENT_RESEARCH_REFUSAL in out and '"arm_set"' not in out


def _fault(env, arming=True):
    return X.inventory_first_fault(IFA.lane_env(env), arming=arming)


def test_a_variant_arm_set_is_accepted_only_exactly_as_pinned():
    """With the offline mark (the simulation's settings): the pin decides. The mark is always set to name
    the configuration the tampered settings ARE, so that the pin -- not the offline rule -- is what refuses."""
    mark = X.INDEPENDENT_RESEARCH_OFFLINE_ENV
    assert _fault(variant_env(30, "0.05")) is None and _fault(variant_env(4, "0")) is None
    # the cap raised in the environment alone, against the default grant
    env = variant_env(4, "0")
    env[X.WINDOW_ORDER_CAP_ENV] = "30"
    env[mark] = "cap30_ret0"
    assert "PINNED" in str(_fault(env)), _fault(env)
    # the cap lowered in the environment against a grant that pins 30, and a different allowed cap
    for other in ("4", "12", "20"):
        env = variant_env(30, "0")
        env[X.WINDOW_ORDER_CAP_ENV] = other
        env[mark] = "cap%s_ret0" % other
        if other == "4":
            env.pop(mark)
        assert "PINNED" in str(_fault(env)), (other, _fault(env))
    # a cap outside the closed set
    for bad in ("5", "13", "29", "31", "100", "12.0", "0"):
        env = variant_env(12, "0")
        env[X.WINDOW_ORDER_CAP_ENV] = bad
        assert _fault(env) is not None, bad


def test_the_retention_activation_is_pinned_in_the_seed_and_in_the_grant():
    # the seed key added against the default grant
    mark = X.INDEPENDENT_RESEARCH_OFFLINE_ENV
    env = variant_env(4, "0")
    seed = json.loads(env[OB.FINAL_PARAMS_ENV])
    env[OB.FINAL_PARAMS_ENV] = json.dumps(dict(seed, **{WW.RETAIN_FROM_KEY: 0.05}))
    env[mark] = "cap4_ret0.05"
    assert "PINNED" in str(_fault(env)), _fault(env)
    # the seed key removed, or changed to the other allowed value, against a grant that pins 0.05
    for new in (None, 0.10):
        env = variant_env(12, "0.05")
        seed = json.loads(env[OB.FINAL_PARAMS_ENV])
        seed.pop(WW.RETAIN_FROM_KEY)
        if new is not None:
            seed[WW.RETAIN_FROM_KEY] = new
        env[OB.FINAL_PARAMS_ENV] = json.dumps(seed)
        env[mark] = "cap12_ret%s" % ("0" if new is None else "0.10")
        assert "PINNED" in str(_fault(env)), (new, _fault(env))
    # a value outside the closed set, and a value that is not a JSON number
    for bad in (0.07, 0.2, 0, -0.05, "0.05", True, None):
        env = variant_env(12, "0.05")
        seed = json.loads(env[OB.FINAL_PARAMS_ENV])
        seed[WW.RETAIN_FROM_KEY] = bad
        env[OB.FINAL_PARAMS_ENV] = json.dumps(seed)
        assert _fault(env) is not None, bad


def test_a_variant_whose_grant_documents_disagree_is_refused():
    env = variant_env(20, "0.10")
    doc = json.loads(env[IA.PIN_DOCS[0]])
    doc[IA.PIN_FIELD] = dict(doc[IA.PIN_FIELD], risk_sends_per_window=30, total_sends_per_window=36)
    env[IA.PIN_DOCS[0]] = json.dumps(doc)
    assert "PINNED" in str(_fault(env)), _fault(env)
    assert IA.pinned(env) == {"bad": "G10_PIN_NOT_THE_SAME_IN_BOTH_DOCUMENTS"}


def test_a_variant_is_checked_against_its_pin_at_every_step_not_only_at_arming():
    env = variant_env(30, "0")
    env[X.WINDOW_ORDER_CAP_ENV] = "12"
    env[X.INDEPENDENT_RESEARCH_OFFLINE_ENV] = "cap12_ret0"
    assert "PINNED" in str(_fault(env, arming=False)), _fault(env, arming=False)
    assert _fault(variant_env(30, "0"), arming=False) is None
    assert _fault(variant_env(4, "0"), arming=False) is None


def test_the_seed_refuses_the_activation_key_outside_the_independent_mode():
    seed = json.loads(variant_env(4, "0.05")[OB.FINAL_PARAMS_ENV])
    assert WW.config({OB.FINAL_PARAMS_ENV: json.dumps(seed), OB.FINAL_ENV: "ON"})[WW.RETAIN_FROM_KEY] == D("0.05")
    seed.pop("independent_v1")
    assert WW.config({OB.FINAL_PARAMS_ENV: json.dumps(seed)}) == WW.INVALID
    for bad in (0.07, "0.05", 1, True):
        doc = dict(json.loads(variant_env(4, "0.05")[OB.FINAL_PARAMS_ENV]), **{WW.RETAIN_FROM_KEY: bad})
        assert WW.config({OB.FINAL_PARAMS_ENV: json.dumps(doc), OB.FINAL_ENV: "ON"}) == WW.INVALID, bad


def test_retention_active_is_the_stated_rule():
    assert WW.retention_active({}, D("0.01")) and not WW.retention_active({}, D("0"))
    cfg = {WW.RETAIN_FROM_KEY: D("0.05")}
    assert not WW.retention_active(cfg, D("0.04")) and WW.retention_active(cfg, D("0.05"))
    assert WW.retention_active(cfg, D("0.20"))


def test_the_grader_refuses_a_pin_outside_the_table():
    env = variant_env(12, "0")
    for key in IA.PIN_DOCS:
        doc = json.loads(env[key])
        doc[IA.PIN_FIELD] = dict(doc[IA.PIN_FIELD], risk_sends_per_window=16, total_sends_per_window=22)
        env[key] = json.dumps(doc)
    assert IA.pinned(env)["bad"].startswith("G10_PINNED_CONFIGURATION_NOT_ALLOWED")
    res = IA.simulate(env, only=["ia_quiet"], campaign=False)
    assert res["ok"] is False and res["failures"][0].startswith("pin:G10_")


# ============================================================== 5. every allowed configuration is graded

CAMPAIGN = ("ia_restart_mid", "ia_three_windows", "ia_final_validator",
            "ia_fee_cross_window_hold", "ia_fee_cross_window_release", "ia_fee_restart_mid_hold",
            "ia_fee_replacement_over_midnight_hold", "ia_fee_replacement_release",
            "ia_fee_replacement_next_utc_day")


@pytest.mark.parametrize("cap,act", VARIANTS)
def test_every_allowed_configuration_passes_the_whole_admission_set(cap, act, tmp_path):
    """All grades (G1..G17) on every scenario and on the campaign runs, on the EXACT package of the
    variant; the send-count grade reads the pinned cap. SCRIPTED SIMULATION."""
    res = IA.simulate(variant_env(cap, act), workdir=str(tmp_path))
    assert res["failures"] == [] and res["ok"] is True, res["failures"]
    assert set(res["capabilities"]) == set(IA.SCENARIOS) | set(CAMPAIGN)
    assert all(v == "PASS" for v in res["capabilities"].values())
    assert res["pin"]["risk_sends"] == str(cap) and D(res["pin"]["retain_from"]) == D(act)
    gb = res["retention_givebacks"]
    if act == "0":
        assert gb == {}                              # the default retention rule: no verdict is waived
    for name, rec in gb.items():
        # what the variant gave back is on the record, and inside the unchanged downside
        assert D("0") < D(rec["best_worst_case_held_usd"]) < D(act)
        assert D(rec["final_worst_case_usd"]) >= D("-0.10") and rec["default_verdict_failures"]


@pytest.mark.parametrize("cap,act", [(12, "0"), (30, "0.10"), (4, "0.05")])
def test_a_research_variant_is_not_admitted_by_the_arming_preflight(cap, act, tmp_path, capsys):
    """THE FENCE, two layers.

    (a) The package exactly as the tool builds it: the offline arming preflight fails on the strategy's own
        set as well -- the service refuses the variant (offline-only), so no scenario runs at all.
    (b) Even with the offline-simulation mark added by hand (which the tool never writes, and with which the
        real transport sends nothing), the preflight still fails: the strategy's own set passes in full, and
        the 43 legacy lines, whose grader is not edited, refuse any window cap above 4 by name and grade
        retention from any positive worst case. None is reconciled away for a variant.
    A research variant therefore cannot be admitted by the preflight either way."""
    p = tmp_path / "arm.json"
    p.write_text(json.dumps(package_env(cap, act)))
    rc = PF.main([str(p), "--conservative-headroom", "1.18", "--venue-headroom", "1.18", "--json"])
    rep = json.loads(capsys.readouterr().out)
    ia = rep["independent_accumulation"]
    assert rc != 0 and rep["ok"] is False
    # every scenario is refused at readiness by the offline-only rule; the validator grade then has
    # nothing to exercise and says so
    assert ia["failures"] and all(X.INDEPENDENT_RESEARCH_OFFLINE_ONLY in f or f.startswith("ia_final_validator:G17_")
                                  for f in ia["failures"]), [f for f in ia["failures"]][:3]
    assert sum(1 for f in ia["failures"] if X.INDEPENDENT_RESEARCH_OFFLINE_ONLY in f) >= len(IA.SCENARIOS)
    assert not any(v == "PASS" for v in ia["capabilities"].values())


@pytest.mark.parametrize("cap,act", [(12, "0"), (30, "0.10"), (4, "0.05")])
def test_a_research_variant_is_not_admitted_by_the_arming_preflight_even_with_the_mark(cap, act, tmp_path,
                                                                                       capsys):
    """Layer (b) of the fence above, as its own test so that each preflight run has the whole per-test time
    allowance: with the offline-simulation mark added by hand the preflight still fails."""
    p = tmp_path / "arm.json"
    p.write_text(json.dumps(variant_env(cap, act)))
    rc = PF.main([str(p), "--conservative-headroom", "1.18", "--venue-headroom", "1.18", "--json"])
    rep = json.loads(capsys.readouterr().out)
    ia = rep["independent_accumulation"]
    assert set(ia["capabilities"]) == set(IA.SCENARIOS) | set(CAMPAIGN)
    assert all(v == "PASS" for v in ia["capabilities"].values()), ia["failures"]
    assert ia["failures"] == []
    assert rc != 0 and rep["ok"] is False and ia["legacy_43"]["still_gating"]
    legacy = set(rep["inventory_first"]["capabilities"])
    assert rep["failures"] and all(f.split(":")[0] in legacy for f in rep["failures"]), rep["failures"]
    if cap > 4:
        assert any("WINDOW_ORDER_CAP_%d_ABOVE_4" % cap in f for f in rep["failures"])


def _graded(cap, act, name, tmp_path, tamper=None):
    env = IFA.lane_env(variant_env(cap, act))
    pin = IA.pinned(env)
    lim = dict(IFA._limits(env), pin=pin)                                                 # noqa: SLF001
    sc = IA.SCENARIOS[name]
    kw = dict(sc.get("kw") or {})
    kw.update(sc["kw_pin"](pin) if sc.get("kw_pin") else {})
    r = IA.run(env, name, sc["path"], workdir=str(tmp_path), settle=sc.get("settle", "1"), **kw)
    return r, lim, pin


def test_the_send_count_grade_reads_the_pinned_cap(tmp_path):
    """Negative controls of G9 / G10 for a variant: the SAME run graded against a smaller pin fails by the
    count, and a lane cap that is not the pinned one fails G10."""
    r, lim, pin = _graded(12, "0", "ia_send_bound", tmp_path)
    assert IA.common(r, lim, pin) == []
    # (was 12 risk-adding sends of 14: a stable quote before every send and the rejection backoff leave
    # this path 5 risk-adding sends of 7 at cap 12; a research cap of 12 or more is not reached on a 5 s step)
    sends = IA._sends(r)                                                                  # noqa: SLF001
    assert len([s for s in sends if s["kind"] in IA.RISK_ADDING]) == 5 and len(sends) == 7
    bad = IA.common(r, lim, None)                                # graded as the default: 4 / 10 / 22
    assert "G9_RISK_ADDING_ORDER_AFTER_4_SENDS" in bad, bad
    assert "G10_WINDOW_ORDER_CAP_NOT_1_TO_4" in bad
    # the total-send count is graded against the pin it is given: one fewer than were sent fails by the count
    assert "G9_SENDS_7_ABOVE_6" in IA.common(r, lim, dict(pin, total_sends=6))
    other = dict(pin, risk_sends=20, total_sends=26, rows=38)
    assert "G10_WINDOW_ORDER_CAP_12_IS_NOT_THE_PINNED_20" in IA.common(r, lim, other)


def test_the_retention_grade_is_applied_from_the_activation_amount(tmp_path):
    """G4 for a variant: a worst case given back from a peak AT OR ABOVE the activation fails exactly as by
    default; one given back from below it is not a G4 failure (G3 still bounds it)."""
    r, lim, pin = _graded(4, "0.05", "ia_retention_activation", tmp_path)
    assert IA.common(r, lim, pin) == []
    log = [l for l in r["if"]["log"] if l["wc"].get("ok")]
    peak = max(l["wc"]["held_floor"] for l in log)
    assert peak >= D("0.10")
    last = log[-1]["wc"]
    last["worst"] = D("0.01")                                    # below half of the held worst case
    assert any(x.startswith("G4_") for x in IA.common(r, lim, pin))
    assert not any(x.startswith("G4_") for x in IA.common(r, lim, dict(pin, retain_from=peak + D("0.01"))))
    last["worst"] = D("-0.11")                                   # G3 is not relaxed by any activation
    assert any(x.startswith("G3_") for x in IA.common(r, lim, dict(pin, retain_from=peak + D("0.01"))))


def test_a_give_back_is_recorded_only_below_the_activation_and_inside_the_downside(tmp_path):
    r, lim, pin = _graded(12, "0.05", "ia_retention_fee", tmp_path)
    assert IA.common(r, lim, pin) == []
    bad = IA.SCENARIOS["ia_retention_fee"]["verdict"](r, lim)
    rec = IA.retention_giveback(r, pin, bad)
    assert bad and rec and D(rec["best_worst_case_held_usd"]) < D("0.05")
    assert D(rec["final_worst_case_usd"]) >= D("-0.10") and rec["default_verdict_failures"] == bad
    # not for the default rule, and not when the held worst case had reached the activation
    assert IA.retention_giveback(r, dict(pin, retain_from=D(rec["best_worst_case_held_usd"])), bad) is None
    r2 = copy.copy(r)
    r2["if"] = dict(r["if"], payoff={IA.UP: D("-0.11"), IA.DOWN: D("0.05")})
    assert IA.retention_giveback(r2, pin, bad) is None


# ============================================================== 6. the comparison harness

def test_the_comparison_covers_the_twelve_configurations_and_the_named_shapes():
    assert len(ECON.CONFIGS) == 12 and ECON.BASELINE in ECON.CONFIGS
    assert {c for c, _ in ECON.CONFIGS} == set(X.INDEPENDENT_WINDOW_CAPS) == set(IA.PINNED_COUNTS)
    assert {a for _, a in ECON.CONFIGS} == set(X.INDEPENDENT_RETAIN_FROM) == set(IA.PINNED_RETAIN_FROM)
    shapes = {s for s, _ in ECON.NAMED.values()}
    assert {"sustained trend", "slow reversal", "fast reversal", "repeated reversals"} <= shapes
    for k in ("0.002", "0.01", "bps100"):
        assert "SENSITIVITY" in ECON.FEE_LABEL[k]
    assert "SIMULATED" in ECON.LABEL
    jobs = ECON.jobs(3)
    per = {}
    for cap, act, kind, key, fee, fill, grid in jobs:
        per.setdefault((cap, act), []).append((kind, key, fee, fill, grid))
    assert len(per) == 12 and len({tuple(v) for v in per.values()}) == 1          # identical paths for all
    conds = {(fee, fill, grid) for _, _, kind, _, fee, fill, grid in jobs if kind == "seeded"}
    assert (None, "THROUGH", 1) in conds and ("bps100", "THROUGH", 5) in conds and (None, "TOUCH", 5) in conds


def test_the_seeded_path_is_deterministic_and_is_a_two_sided_book():
    a, sa = ECON.seeded_path(7)
    b, sb = ECON.seeded_path(7)
    assert sa == sb and [a(t) for t in range(0, 300, 5)] == [b(t) for t in range(0, 300, 5)]
    assert all(D("0.02") <= a(t)["bid"] < a(t)["ask"] <= D("0.98") for t in range(0, 300, 5))
    outcomes = {ECON.seeded_path(s)[1] for s in range(20)}
    assert outcomes == {"0", "1"}
    # the fine grid is the SAME path at every 5 s point (same book, same exact probability, same outcome)
    f, sf = ECON.seeded_path(7, 1)
    assert sf == sa and [f(t) for t in range(0, 300, 5)] == [a(t) for t in range(0, 300, 5)]
    assert all(abs(f.p(t) - a.p(t)) < 1e-12 for t in range(0, 300, 5))


def test_volatility_is_not_a_parameter_of_the_seeded_model():
    """The historical scale factor cancels: X / scale is the same unit walk for both, so the two halves of
    the sample are one model with different random draws, not a robustness test."""
    import math
    import random
    for i in (3, 43):
        xs, vol = ECON._coarse(i)                                                         # noqa: SLF001
        r = random.Random((i % 40) * 1000003 + int(round(vol * 1e6)))
        walk = [0.0]
        for _ in range(60):
            walk.append(walk[-1] + math.sqrt(5) * r.gauss(0, 1))
        assert max(abs(x / vol - w) for x, w in zip(xs, walk)) < 1e-9


def test_the_seeded_model_is_a_martingale_so_no_configuration_has_an_edge_to_find():
    """E[UP wins | book at t] is the model probability itself: over many paths the settlement frequency of
    the paths whose mid is in a band matches the band (checked loosely at t = 150 s)."""
    hi = [i for i in range(400) if ECON.seeded_path(i)[0].p(150) > 0.5]
    won = sum(1 for i in hi if ECON.seeded_path(i)[1] == "1")
    mean_p = sum(ECON.seeded_path(i)[0].p(150) for i in hi) / len(hi)
    assert abs(won / len(hi) - mean_p) < 0.08


@pytest.mark.parametrize("cap,act", [(4, "0"), (30, "0.10")])
def test_one_simulated_window_is_reproducible_and_inside_every_limit(cap, act):
    rows = [ECON.run_job((cap, act, "seeded", 43, fee, "THROUGH", grid))
            for fee, grid in ((None, 5), ("0.01", 5), ("bps100", 5), (None, 1))]
    again = ECON.run_job((cap, act, "seeded", 43, None, "THROUGH", 5))
    assert "error" not in rows[0] and rows[0] == again
    for r in rows:
        assert r["grades"] == [] and D(r["worst_modeled"]) >= D("-0.10")
        assert D(r["peak_exposure"]) <= D("1.00") and D(r["max_one_sided"]) <= D("0.20")
        assert r["risk_sends"] <= cap and r["sends"] <= cap + 6
        assert D(r["net"]) == D(r["pay_up"] if r["settle"] == "UP" else r["pay_down"])
        assert D(r["commission"]) >= 0
    assert D(rows[0]["commission"]) == 0
    if rows[2]["fills"]:
        assert D("0") < D(rows[2]["commission"]) < D("0.01") * rows[2]["fills"]        # basis points, not flat
    named = ECON.run_job((cap, act, "named", "trend_down", None, "THROUGH", 5))
    assert "net" not in named and D(named["pay_up"]) > 0 > D(named["pay_down"]) >= D("-0.10")


def test_the_aggregate_pairs_every_configuration_with_the_default_on_the_same_paths():
    rows = []
    for cap, act in ((4, "0"), (12, "0")):
        for seed, net in ((0, "0.02"), (1, "-0.05")):
            rows.append({"cap": cap, "act": act, "path": "seed%d" % seed, "fee": "0", "fill": "THROUGH",
                         "kind": "seeded", "net": net if cap == 4 else str(D(net) + D("0.01")),
                         "up": "0.10", "down": "0.10" if seed == 0 else "0", "pairs": "0.10" if seed == 0 else "0",
                         "sends": 3, "dust_sends": 0, "cancels": 1, "worst_modeled": "-0.05",
                         "model_expected": "-0.01" if cap == 4 else "-0.03", "fall_from_peak": "0.02",
                         "peak_exposure": "0.09", "peak_floor": "0.02" if seed == 0 else "0", "grades": [],
                         "pay_up": net, "pay_down": net if seed == 0 else "0.05"})
    agg = ECON.aggregate(rows)
    assert agg["label"] == ECON.LABEL and len(agg["seeded"]) == 2
    base, var = agg["seeded"]
    assert base["vs_default_mean"] == 0 and abs(var["vs_default_mean"] - 0.01) < 1e-9
    assert var["vs_default_better"] == 2 and var["vs_default_worse"] == 0
    assert abs(base["mean_model_expected"] + 0.01) < 1e-9 and abs(var["vs_default_expected_mean"] + 0.02) < 1e-9
    assert abs(base["luck_realized_minus_expected"] - (-0.015 + 0.01)) < 1e-9
    assert base["share_profitable_either_outcome"] == 0.5 and base["mean_end_unmatched"] == 0.05
    assert abs(base["max_drawdown_cumulative_net"] - 0.05) < 1e-9 and base["max_fall_of_worst_case_from_peak"] == 0.02
    be = base["breakeven"]
    assert abs(be["breakeven_win_share"] - 0.05 / 0.07) < 1e-9 and be["observed_win_share"] == 0.5
    assert abs(be["breakeven_locked_share"] - 0.05 / 0.07) < 1e-9
