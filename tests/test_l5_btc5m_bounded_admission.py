"""Frozen, offline BTC5m admission controls. No external calls or exported packages.

Run with pytest. To diagnose a difference, use isolate(full, "0.40") locally
with a sanitized package. It copies only a fixed set of controller inputs into
the simulator. It never exports a package or reads an account. No result is
evidence of returns, fill probability, or permission to trade.
"""


import datetime as dt
import json
import sys
from decimal import Decimal as D
from unittest.mock import patch

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_profit_keep as PK
from src import l5_btc5m_readiness as R
from src import l5_btc5m_winwin_seed as W
from src import l5_campaign_approval as CA
from src import l5_live_authorization as AUTH
from tests import l5_btc5m_admission_check as A

START = dt.datetime(2026, 12, 22, 18, 15, tzinfo=dt.timezone.utc)
MINUTE = dt.timedelta(minutes=1)
STOP = START + 60 * MINUTE
GRACE = STOP + 15 * MINUTE
SLOTS = [START + i * 5 * MINUTE for i in range(12)]
PIN = "d3724c98b1b44201b73c2a1bf51040bf521e1d52"
TAG = "research-only-do-not-deploy"
K = "L5_BTC5M_"
GRACE_ISSUE = ("hard_expiry", "L5_PERSISTENT_ENVELOPE.expires_utc",
               "DEADLINE_DIFFERS_FROM_HARD_EXPIRY")
PAIRED = ("OPEN_PAIR_OR_SKIP", "OPEN_PAIR_PREVALIDATE")
BASE = PAIRED + (
    "SIMUL_OPEN", "C6_INTEGRATED", "WHOLEPOS_SIZING", "WHOLEPOS_SURPLUS",
    "WHOLE_POSITION_REBALANCE", "WW_CHEAP_LADDER", "WW_FILL_REASSESS",
    "WW_PAYOFF_SLOTS", "OPEN_MOVE_FROM_FILL", "FB_FAST_CANCEL_CONFIRM",
    "OPEN_ATTRIBUTION", "RACED_FILL_RECOVERY", "RESV_GROSS_LOSS_SPLIT",
    "FINISHED_WINDOW_WORST_CASE", "PREV_WINDOW_READ_RETRY",
    "RUNTIME_CONSERVATIVE_LIFETIME", "RELEASE_PIN")
RESEARCH = ("OPEN_FEE_ROOM", "OPEN_CANCEL_RECONCILE", "OPEN_REBOUND",
            "WW_INCREMENTAL_REPAIR", "WW_RUNG_EDGE")
BUILD = ("WW_POSITION_BUILD",)


def require(ok, label):
    if not ok:
        raise RuntimeError(label)


def reference(q):
    """Independent limits. Never read the candidate's table to define its constraints."""
    require(q in ("0.40", "0.50"), "fixture quantity")
    stock = P.STAGE.stage_table(q, 12)
    table = dict(stock, taker_allowance_usd="0.03", campaign_loss_usd="0.70",
                 daily_loss_usd="4.00", scaling="OPEN_QTY")
    bound = {"0.40": ".32", "0.50": ".40"}[q]
    for key, expected in (("unmatched_usd", bound), ("window_loss_usd", bound),
                          ("side_usd", "1.20"), ("exposure_usd", "2.00"),
                          ("taker_allowance_per_contract_usd", ".08")):
        require(D(table[key]) == D(expected), "stock table drift")
    for key in ("taker_allowance_usd", "campaign_loss_usd", "daily_loss_usd"):
        require(D(table[key]) <= D(stock[key]), "looser than stock")
    return table


def fixture(q):
    table = reference(q)
    taker = table["taker_allowance_usd"]
    bound = table["window_loss_usd"]
    limits = dict(t0=START, issued=START - 40 * MINUTE, deployment=TAG, n=12,
                  accumulation=True, loss_usd="0.70", window_loss_usd=bound,
                  exposure_usd="2.00", daily_loss_usd="4.00", stop_k=3,
                  stop_usd="0.0001")  # three losses at ledger precision
    with patch.object(P, "STAGE_TABLE", table):
        pkg = P.build(**limits, campaign_id=TAG, release_sha=PIN, open_qty=q,
                      window_loss_usd_all=bound, unmatched_usd=bound,
                      hard_expiry=STOP, grace_watchdog_expiry=STOP, settlement_grace_minutes=15,
                      accumulation_all=True, dynamic_accum=True, adaptive_completion="ON",
                      ac_budget_usd="0.05", ww_open_taker_pair_cap="1.15",
                      ww_open_taker_max_loss_usd=taker, ww_open_taker_wait_s="30",
                      ww_open_taker_move_ticks="20", ww_completion_payoff="ACCUMULATION",
                      max_submissions=960, max_replace=960)
        require(P.validate(pkg, **limits) == [GRACE_ISSUE], "grace requires opt-in")
        require(not P.validate(pkg, **limits, hard_expiry=STOP, grace_watchdog_expiry=STOP,
                              settlement_grace_minutes=15, release_sha=PIN),"opt in")
        e = P.arm_set(pkg, {K+"CAMPAIGN": "ON", K+"ACCUMULATION": "ALL",
                            **P.winwin_phased_vars(True, mode=2, two_sided_open=True)})
        require(not P.stage_failures(e) and not P.window_count_failures(e, 12), "stage")
    e.update(A.SERVICE_ENV)
    e.update({K + name: "ON" for name in BASE + RESEARCH + BUILD})
    e.update({K + k: v for k, v in {
        "STRADDLE_PAIR_CEILING": "0.99", "WW_OPEN_TAKER_FEE_ROUNDING": "VENUE",
        "WW_LOT_COMPLEMENT_CEILING": "0.98", "WW_LOSS_OPEN_RETAIN_BUDGET_USD": "0.05",
        "WW_PROFIT_KEEP": '{"retain":0.60}', "KEEP_VALID_RESTING": "1",
        "WW_FINISH_GAP": "REPAIR", "OPEN_PATIENT_WAIT_S": "30",
        "TAKER_COMPLETION": "NO", "TAKER_SLIPPAGE_TICKS": "0",
    }.items()})
    e[P.X.ACCOUNT_CAP_ENV] = "7.50"
    with patch.object(P, "STAGE_TABLE", reference(q)):
        require(not P.validate(e, **limits, hard_expiry=STOP, grace_watchdog_expiry=STOP,
                              settlement_grace_minutes=15, release_sha=PIN),"effective set")
    return e


def wiring(e):
    require(e.get(K+"TAKER_SLIPPAGE_TICKS") == "0", "explicit offer limit")
    require(K+"SIZE_S1_LIMITS" not in e, "stale S1")
    require(D(e[P.X.ACCOUNT_CAP_ENV]) == D("7.50"), "account")
    require(D(e[K+"STRADDLE_MAX_SIDE_USD"]) == D("1.20"), "side")
    require(all(e.get(K+k) == "ON" for k in BASE + RESEARCH + BUILD), "missing dependency")
    require(getattr(W, "POSITION_BUILD_ENV", None) == K+"WW_POSITION_BUILD", "patch missing")
    require(P.STAGE.scaled_stage(e) and not P.STAGE.readiness_failures(e), "scaled stage")
    require(not P.X.ww_combined_on(e) and DI.engine_config(e)["speculative"] == "OFF" and K+"WW_PREPAIR_ACCUM" not in e, "pre-pair")
    require(PK.config(e)["retain"] == D(".60") and PK.config(e)["recover"], "profit protection")
    require(D(e[K+"OPEN_QTY"]) in (D(".40"),D(".50")) and
            W.config(e)["max_imbalance_shares"] == D(e[K+"OPEN_QTY"]), "imbalance allowance")
    cfg = P.X.ww_open_taker_cfg(e)
    require(isinstance(cfg, dict) and cfg["open_recovery_max_loss_usd"] == D(".03") and
            cfg["open_recovery_pair_cap"] == D("1.15") and cfg["fb_wait_s"] == 30, "recovery")
    require(e[K+"WW_FINISH_GAP"] == "REPAIR" and e[K+"TAKER_COMPLETION"] == "NO", "scope")
    halt = json.loads(e[K+"CAMPAIGN_LOSS_HALT"])
    hist = {str(i): dict(pnl="-.0001", at=SLOTS[i]) for i in range(3)}
    require(P.X.campaign_loss_verdict(halt, hist, SLOTS[3]).get("reason") ==
            "CONSECUTIVE_LOSS_STOP", "three-loss halt")
    require(P.HX.effective(e)["expiry"] == STOP, "effective trading deadline")
    clocks = dict(P.HX.sources(e))
    require(clocks.pop("L5_PERSISTENT_ENVELOPE.expires_utc") == GRACE and clocks
            and all(t == STOP for t in clocks.values()), "deadline mismatch")


def verdict(e, slot, now=None, pin=PIN):
    when = now or slot
    # Synthetic clock and role for the repository's offline readiness evaluator.
    x = dict(e, RAILWAY_GIT_COMMIT_SHA=pin, L5_DEPLOYMENT_ID=TAG, L5_EXPERIMENT_ID=TAG,
             L5_CAMPAIGN_APPROVAL=e["L5_CAMPAIGN_APPROVAL_BTC5M"])
    x[AUTH.OWNER_ROLE_ENV] = x[AUTH.SERVICE_ROLE_ENV] = "l5-btc5m-live"
    x["PMUS_Q1_ARM"] = x["PMUS_Q1_SESSION_ID"] = TAG
    with patch.object(CA, "approval_gate", lambda: CA.ApprovalGate(
            CA.EnvApprovalStore(), max_age_s=CA.MAX_CAMPAIGN_S, now_fn=lambda: when)):
        return R.evaluate(market=P.slug(slot), now=when, env=x)


def check(e):
    wiring(e)
    for name in BASE + RESEARCH + BUILD:
        try:
            wiring(dict(e, **{K+name: ""}))
        except RuntimeError as why:
            require(str(why) == "missing dependency", name)
        else:
            raise RuntimeError("silent omission " + name)
    for t in SLOTS:
        require(verdict(e, t)["ready"], P._z(t))
        require(not verdict(e, t, pin="1"*40)["ready"], "wrong SHA")
        require(not verdict(dict(e, **P.closeout_set()), t)["ready"], "disarm")
    for t in [START - 5 * MINUTE, STOP, STOP + 5 * MINUTE, STOP + 10 * MINUTE, GRACE]:
        require(not verdict(e, t)["ready"], "out-of-plan market")
    # The last slug is valid, so this checks time, not just the market list.
    for t in (STOP, STOP + dt.timedelta(microseconds=1), STOP + 10 * MINUTE, GRACE):
        require(not verdict(e, SLOTS[-1], t)["ready"], "late last market")
    for missing in PAIRED:
        one = dict(e, **{K+missing: "OFF"})
        rows = A.simulate_admission(one, {"stranded_mild": A.SCENARIOS["stranded_mild"]},
                                    conservative_headroom="0.70", venue_headroom="0.70")
        run = rows["runs"]["stranded_mild"]
        require(run["preflight"] == "PASSED" and run["capabilities"]["a_open"] and
                not run["capabilities"]["b_stranded_recovery"], missing)
    report = A.simulate_admission(e, conservative_headroom="0.70", venue_headroom="0.70")
    require(report["ok"], report["failures"])
    for name, run in report["runs"].items():
        require(run["reconcile"]["qty_match"], "ledger " + name)
        require(sum(o["post_only"] is False for o in run["orders"]) <= 1, "taker count")


@pytest.mark.parametrize("q", ["0.40", "0.50"])
def test_bounded_fixture(q):
    check(fixture(q))


@pytest.mark.parametrize("key,val", [
    ("TAKER_SLIPPAGE_TICKS", "1"), ("TAKER_SLIPPAGE_TICKS", ""),
    ("SIZE_S1_LIMITS", "{}"), ("WW_FINISH_GAP", "ON"), ("WW_PREPAIR_ACCUM", "ON"),
    ("WW_PROFIT_KEEP", '{"retain":0.50}'), ("STRADDLE_MAX_SIDE_USD", "1.21"),
    ("WW_OPEN_TAKER_MAX_LOSS_USD", "0.04"), ("TAKER_COMPLETION", "YES")])
def test_unintended_setting(key, val):
    with pytest.raises(RuntimeError):
        wiring(dict(fixture("0.50"), **{K+key: val}))


@pytest.mark.parametrize("key", ["window_loss_usd", "unmatched_usd", "campaign_loss_usd",
                                 "daily_loss_usd", "taker_allowance_usd"])
def test_internal_consistency_cannot_authorize_a_different_stage(key):
    e = fixture("0.50")
    st = reference("0.50")
    st[key] = str(D(st[key]) + D(".01"))
    e[P.STAGE.ENV] = json.dumps(st)
    for doc in P.STAGE.AUTHORIZING_DOCS:
        e[doc] = json.dumps(dict(json.loads(e[doc]), **{P.STAGE.DOC_FIELD: st}))
    with patch.object(P, "STAGE_TABLE", reference("0.50")):
        assert any(x[-1] == "NOT_THE_STAGE_TABLE" for x in P.stage_failures(e))


def test_refuse_stale_s1_even_if_size_alternate_is_off():
    e = fixture("0.50")
    e[K+"SIZE_S1_LIMITS"] = "{}"
    with patch.object(P, "STAGE_TABLE", reference("0.50")):
        issues = P.validate(e, t0=START, issued=START-40*MINUTE, deployment=TAG, n=12,
                            accumulation=True, loss_usd="0.70", window_loss_usd="0.40",
                            exposure_usd="2.00", daily_loss_usd="4.00", stop_k=3, stop_usd="0.0001",
                            hard_expiry=STOP, grace_watchdog_expiry=STOP,
                            settlement_grace_minutes=15, release_sha=PIN)
    assert any(x[-1] == "S1_LIMITS_WITHOUT_DOCUMENT_FIELD" for x in issues)


# Do not transfer grants, credentials, paths, endpoints, release IDs, stage tables
# or approvals. Test only these inputs, in an in-memory, synthetic package.
INPUTS = tuple(K + field for field in (
    "SIZE_AWARE_LOTS", "LADDER_RUNG_SCALE", "WINWIN_SEED_PARAMS", "WW_CHEAP_LADDER",
    "WW_PAYOFF_SLOTS", "WINWIN_POSTPAIR_SIZING", "WINWIN_COMPLETION_REPRICE",
    "WINWIN_COMPLETION_CAP", "WINWIN_COMPLETION_RISK", "WW_LOT_COMPLEMENT_CEILING",
    "WW_LOSS_OPEN_RETAIN_BUDGET_USD", "STRADDLE_PAIR_CEILING",
    "WINWIN_PROTECT", "PROGRESSIVE_EXPAND_RESERVE", "KEEP_VALID_RESTING", "WW_FILL_REASSESS",
    "CAUSAL_LADDER", "WW_COMPLETION_PAYOFF", "DYNAMIC_SIZING", "EXPAND_FILL"))


def _signature(e, name):
    r = A.simulate_admission(e, {name: A.SCENARIOS[name]},
                             conservative_headroom="0.70", venue_headroom="0.70")["runs"][name]
    if (r.get("error") or r.get("preflight") != "PASSED" or r["halted"] or r["working_at_close"]
            or not r["reconcile"]["qty_match"] or not r["reconcile"]["cost_match"]):
        return {"status": "INVALID"}
    missing = tuple(k for k in A.CAPS if name in A.REQUIRED_IN.get(k, ()) and not r["capabilities"][k])
    return {"status": "OPEN" if r["capabilities"]["a_open"] else "NO_OPEN",
            "missing": missing, "reasons": r["decision_counts"]}


def isolate(full, q, name="oscillating_fast"):
    """One bounded diagnosis of an observed admission failure. Never a release check."""
    require(name in ("oscillating_fast", "reversals"), "scenario")
    base = fixture(q)
    require(D(full[K+"OPEN_QTY"]) == D(q), "different opening sizes")
    diff = tuple(k for k in INPUTS if base.get(k) != full.get(k))
    cache = {}

    def probe(keys):
        if keys not in cache:
            e = dict(base)
            for k in keys:
                if k in full:
                    e[k] = full[k]
                else:
                    e.pop(k, None)
            cache[keys] = _signature(e, name)
        return cache[keys]

    a, b = probe(()), probe(diff)
    out = dict(inputs=diff, reference=a, combined=b, status="UNRESOLVED")
    if (a["status"] != "OPEN" or a["missing"] or b["status"] != "OPEN" or not b["missing"]):
        return out
    # Preserve the whole failure signature. An invalid config or blocked open
    # cannot explain a missing post-pair add. A result may be an interaction.
    remaining = diff
    for key in diff:
        trial = tuple(k for k in remaining if k != key)
        r = probe(trial)
        if r["status"] == "OPEN" and r["missing"] == b["missing"]:
            remaining = trial
    repeat = dict(base)
    for k in remaining:
        if k in full:
            repeat[k] = full[k]
        else:
            repeat.pop(k, None)
    r = _signature(repeat, name)
    if r["status"] == "OPEN" and r["missing"] == b["missing"]:
        out.update(status="REPRODUCED_SUBSET", subset=remaining, evidence=r)
    return out


@pytest.mark.parametrize("fail", ["single", "interaction", "invalid", "unstable", "none"])
def test_isolate(monkeypatch, fail):
    k, j, other = INPUTS[:3]
    full = {K+"OPEN_QTY": ".40", k: "one", j: "two", other: "three", "SECRET": "never copy"}
    monkeypatch.setattr(sys.modules[__name__], "fixture", lambda q: {})
    calls = []

    def fake(e, name):
        calls.append(e)
        assert set(e) <= set(INPUTS)
        if fail == "invalid" and k in e:
            return {"status": "INVALID"}
        hit = k in e and (fail == "single" or (fail == "interaction" and j in e)
                          or (fail == "unstable" and sum(x == e for x in calls) == 1))
        return dict(status="OPEN", missing=("c",) if hit else (), reasons={})

    monkeypatch.setattr(sys.modules[__name__], "_signature", fake)
    result = isolate(full, "0.40")
    assert "never copy" not in str(result)
    if fail in ("single", "interaction"):
        assert result["subset"] == ((k,) if fail == "single" else (k, j))
    else:
        assert result["status"] == "UNRESOLVED"
    assert len(calls) <= len(INPUTS) + 3


@pytest.mark.parametrize("key", ["WINWIN_SEED_PARAMS", "WINWIN_PROTECT"])
def test_isolate_distinguishes_two_causes_of_same_failure(key):
    e = fixture("0.40")
    k = K+key
    e[k] = ("ON" if key == "WINWIN_PROTECT" else
            json.dumps(dict(json.loads(e[k]), min_qty="0.05")))
    out = isolate(e, "0.40")
    assert out["subset"] == (k,)
    assert out["evidence"]["missing"] == A.CAPS[2:]


@pytest.mark.parametrize("reverse,charge", [(False, ".02830450"), (True, ".02366200")])
@pytest.mark.parametrize("fill,outcome", [("0", "NONE"), (".22", "PARTIAL"), (".50", "FILLED")])
def test_rebound_with_three_cent_allowance(monkeypatch, reverse, charge, fill, outcome):
    # Two recorded quotes. Trigger through post-cancel recheck. No fill inference.
    from tests import test_l5_btc5m_live_open_repairs as T

    exercise = T.exercise

    def bounded(**kwargs):
        setup = kwargs.pop("setup")

        def prepare(ex, env):
            now = setup(ex, env)
            env[T.X.WW_OPEN_TAKER_LOSS_ENV] = "0.03"
            return now

        return exercise(setup=prepare, **kwargs)

    monkeypatch.setattr(T, "exercise", bounded)
    trace, ex = T.trade(monkeypatch, reverse=reverse, simulated_fill=fill)
    assert D(trace["plan"]["max_open_loss_usd"]) == D(".03")
    assert D(trace["plan"]["charge_usd"]) == D(charge)
    assert trace["outcome"] == outcome
    ex._place.assert_called_once()
    # An unreadable real order remains uncertain. This fixture instead writes
    # CANCELLED even on a failed read. Exercise that fault for one step only.
    bad_read, refused = T.trade(monkeypatch, reverse=reverse, read_ok=False)
    assert bad_read["outcome"] == "CANCEL_CONFIRMED_REEVALUATE_NEXT_STEP"
    refused._place.assert_not_called()
    for fault in (dict(terminal=False), dict(fresh=".75"),
                  dict(prior=True), dict(race=".50")):
        _, blocked = T.trade(monkeypatch, reverse=reverse, simulated_fill=fill, **fault)
        blocked._place.assert_not_called()


# Offline mechanism check. The early quotes come from Dec 22. Timing, depth,
# cancellation and the filled-at-limit response are controlled test inputs.
@pytest.mark.parametrize("up_first", [False, True], ids=["1455", "1500"])
@pytest.mark.parametrize("variant", ["at_offer", "one_tick", "late", "no_rebound", "no_fast_read"])
def test_recovery_reaches_transport_after_confirmed_cancel(tmp_path, up_first, variant):
    from tests import test_l5_btc5m_winwin_live_fix2 as F

    e = fixture("0.50")
    wiring(e)
    if variant == "one_tick":
        e[K+"TAKER_SLIPPAGE_TICKS"] = "1"
    if variant == "no_rebound":
        e[K+"OPEN_REBOUND"] = "OFF"
    if variant == "no_fast_read":
        e[K+"OPEN_CANCEL_RECONCILE"] = "OFF"

    def book(t):
        if t < 7.4:
            pair = (".53", ".54") if up_first else (".50", ".51")
        elif t < 21:
            pair = (".43", ".44") if up_first else (".68", ".69")
        elif t < (25.8 if variant == "late" else 29):
            pair = (".46", ".47") if up_first else (".58", ".59")
        else:
            pair = (".34", ".35") if up_first else (".63", ".64")
        return dict(bid=D(pair[0]), ask=D(pair[1]), age_s=.05)

    def prepare(sim):
        v = sim.venue
        cancel, read = v.cancel, v.order

        def delayed(oid, market_slug=None):
            ack = cancel(oid, market_slug)
            if len(v.cancelled) == 1:
                v.lag[oid] = 3  # first cancel pending for three venue reads
            return ack

        def report(oid):
            row = read(oid)
            if oid in v.full and v.by_oid[oid]["post_only"] is False:
                row["commissionNotionalTotalCollected"] = {"value": ".01"}
            return row

        v.cancel, v.order = delayed, report

    crossed = []

    def after(sim, oid, intent):
        if intent["post_only"] is False:
            v = sim.venue
            q = book(sim.clock() - F.T0.timestamp())
            crossed.append(all(o in v.retired and v.lag[o] <= 0 for o in v.by_oid
                               if o != oid and o not in v.full))
            offer = q["ask"] if intent["side"] == "UP" else 1 - q["bid"]
            if offer <= D(intent["price"]):
                v.fill(oid)

    def trace(sim, out):
        out["decisions"] = {s["t_in_window_s"]: (s.get("maker_hybrid") or {}).get("fallback")
                            for s in sim.steps()}

    r = A.run_scenario(e, "rebound", book, conservative=D(".70"), venue=D(".70"),
                       workdir=str(tmp_path), prepare=prepare, inspect=trace, post_submit=after)
    assert r["preflight"] == "PASSED" and not r.get("error") and not r["halted"]
    assert not r["working_at_close"] and not r["blocked"]
    rec = r["reconcile"]
    assert rec["qty_match"] and rec["cost_match"]
    assert {(o["side"], D(o["price"]), D(o["qty"])) for o in r["orders"][:2]} == {
        ("UP", D(".48" if up_first else ".45"), D(".50")),
        ("DOWN", D(".41" if up_first else ".44"), D(".50"))}
    attempts = [o for o in r["orders"] if o["post_only"] is False]
    step = r["decisions"][25]
    assert D(step["plan"]["max_open_loss_usd"]) == D(".03")
    if variant == "one_tick" and not up_first:
        assert D(step["plan"]["limit"]) == D(".60")
        assert D(step["plan"]["qty"]) == D(".45") < D(step["plan"]["gap"])
        assert step["outcome"] == "WAITING_MAKER"
    if variant == "at_offer" or (variant == "one_tick" and up_first):
        assert step["outcome"] == "CANCEL_PENDING" and step["eval"]["by_rebound"]
        assert crossed == [True] and len(attempts) == 1
        o, = attempts
        assert o["side"] == ("DOWN" if up_first else "UP") and o["t"] == 26
        price = D(".54" if up_first else ".59") + (D(".01") if variant == "one_tick" else 0)
        assert D(o["price"]) == price and D(o["qty"]) == D(".50")
        assert D(rec["fees_usd"]) == D(".01")
        pnl = D(".50") * (1 - price - D(".48" if up_first else ".44")) - D(".01")
        assert D(rec["payoff_if_up_usd"]) == D(rec["payoff_if_down_usd"]) == pnl
    else:
        assert not crossed and not attempts
        assert D(rec["rows_qty"]["DOWN" if up_first else "UP"]) == 0
        if variant in ("late", "no_fast_read"):
            assert step["outcome"] == "CANCEL_PENDING"


@pytest.mark.parametrize("enabled", [True, False])
def test_recovery_fee_room_in_session(tmp_path, enabled):
    from tests import test_l5_btc5m_winwin_live_fix2 as F

    # 15:30 analogue. Keep the five earlier results on both ledgers.
    # The synthetic .46/.43 opening has the same .23 single-leg risk
    # as the observed .46/.45. No claim about a subsequent fill.
    e = fixture("0.50")
    if not enabled:
        e[K+"OPEN_FEE_ROOM"] = "OFF"
    history = {"test-%d" % i: x for i, x in enumerate(
        [".0350", ".1654", "-.2200", "-.2400", ".0390"])}
    original = A._account_doc

    def prepare(sim):
        for i, (key, net) in enumerate(history.items()):
            sim.ex._ledger["settled"][key] = dict(
                settled_at=(F.T0 - (6-i)*MINUTE).isoformat(), settlement_pnl=net)

    def snapshot(now, conservative, venue):
        doc = original(now, conservative, venue)
        risk = doc["account_risk"]
        risk["retired_results_utc_day"] = dict(utc_day=risk["utc_day"], results=history)
        return doc

    with patch.object(A, "_account_doc", snapshot):
        r = A.run_scenario(e, "fee_room", lambda t: dict(bid=D(".51"), ask=D(".52"), age_s=.05),
                           conservative=D(".70"), venue=D(".70"), workdir=str(tmp_path),
                           prepare=prepare)
    assert r["preflight"] == "PASSED" and not r.get("error") and not r["halted"]
    assert not r["working_at_close"] and not r["blocked"]
    if enabled:
        assert not r["orders"]
        assert r["refusals"]["OPEN_PAIR_OR_SKIP:SET_PRECHECK:OPEN_RECOVERY_FEE_ROOM"] > 0
    else:
        assert {(o["side"], D(o["price"]), D(o["qty"])) for o in r["orders"][:2]} == {
            ("UP", D(".46"), D(".50")), ("DOWN", D(".43"), D(".50"))}
