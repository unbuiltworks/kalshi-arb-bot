"""The simple-rules admission set (tests/l5_btc5m_simple_rules_admission) and its selection by the official
preflight script. The six existing scenarios, their predicates and their tests are not touched here."""
import io
import json
from contextlib import redirect_stdout
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_admission_preflight as PF
from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_execution as X
from src import l5_btc5m_simple_rules as SRM
from src import l5_live_safety as SAFE
from tests import l5_btc5m_admission_check as A
from tests import l5_btc5m_simple_rules_admission as SRA
from tests import test_l5_btc5m_0140_recovery_retry as T
from tests.test_l5_btc5m_retention_controls import settings, lane, maker  # noqa: F401

SR = "L5_BTC5M_SIMPLE_RULES"
NOT_ON = ["", "OFF", "on", "On", "1", "YES", "TRUE", " ON", "ON ", "ON\n", "0", None]
LEGACY = {"open_qty": "0.50", "campaign_cap_usd": "0.50", "conservative_headroom_usd": "0.7604",
          "venue_headroom_usd": "20.7", "capabilities": {c: "PASS" for c in A.CAPS},
          "reservation_refusals": {}, "runs": {"stranded_mild": {"recovery_check": {"ok": None}}},
          "failures": [], "ok": True}
LEGACY_TEXT = ("open_qty=0.50 campaign_cap=0.50 conservative_headroom=0.7604\n"
               "  a_open                             PASS\n"
               "  b_stranded_recovery                PASS\n"
               "  c_falling_accumulation             PASS\n"
               "  d_complement                       PASS\n"
               "  e_pivot_rebalance                  PASS\n"
               "  f_reaccumulate_after_rebalance     PASS\n"
               "SIMULATED_STRANDED_RECOVERY_FILL=UNPROVEN\n"
               "ADMISSION_PREFLIGHT=PASS\n")


def legacy():
    return json.loads(json.dumps(LEGACY))


def script(mp, tmp_path, env, *args, sr=None):
    """main() on a lane file, with the six-scenario report canned and the simple-rules set either canned
    (`sr`) or forbidden to run (None): -> (exit code, stdout, times the set ran)."""
    f = tmp_path / "lane.json"
    f.write_text(json.dumps({k: v for k, v in env.items() if v is not None}))
    ran = []
    mp.setattr(A, "simulate_admission", lambda e, **k: legacy())

    def simulate(e, **k):
        ran.append(dict(e))
        if sr is None:
            raise AssertionError("the simple-rules set ran without the selector")
        return json.loads(json.dumps(sr))
    mp.setattr(SRA, "simulate", simulate)
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = PF.main([str(f), "--conservative-headroom", "0.7604"] + list(args))
    return code, buf.getvalue(), len(ran)


def sr_report(fail=()):
    caps = {c: ("FAIL" if c in fail else "PASS") for c in SRA.CAPS}
    return {"capabilities": caps, "reservation_refusals": {}, "runs": {}, "failures": list(fail), "ok": not fail}


def test_criteria_are_the_rule_numbers_and_the_selector_is_the_executors():
    assert (SRA.TICK, SRA.OPEN_PAIR_MAX, SRA.COMPLETE_PAIR_MAX, SRA.LADDER_STEP) == (
        SRM.TICK, SRM.OPEN_PAIR_MAX, SRM.COMPLETE_PAIR_MAX, SRM.LADDER_STEP) == (
        D("0.01"), D("1.00"), D("0.99"), D("0.05"))
    assert SRM.BEHIND_TICKS == 1
    assert SRA.SELECTOR == PF.SIMPLE_RULES_SELECTOR == X.SIMPLE_RULES_ENV == SR
    assert D(SRA.STALE_AGE_S) > SAFE.AUTH_PRICING_MAX_STREAM_AGE_S
    assert set(SRA.REQUIRED_IN) == set(SRA.CAPS) and not set(SRA.CAPS) & set(A.CAPS)
    assert all(set(v) <= set(SRA.SCENARIOS) and v for v in SRA.REQUIRED_IN.values())
    assert not set(SRA.SCENARIOS) & set(A.SCENARIOS)
    assert all(len(c) <= 34 for c in SRA.CAPS)                   # the preflight's column


@pytest.mark.parametrize("value", NOT_ON)
def test_without_exactly_on_the_script_is_what_it_was(monkeypatch, tmp_path, value):
    assert SRA.selected({SR: value}) is False and SRA.selected({}) is False
    code, text, ran = script(monkeypatch, tmp_path, {SR: value, "L5_BTC5M_OPEN_QTY": "0.50"})
    assert (code, text, ran) == (0, LEGACY_TEXT, 0)
    code, text, ran = script(monkeypatch, tmp_path, {SR: value}, "--json")
    assert code == 0 and ran == 0 and json.loads(text) == LEGACY


def test_with_exactly_on_the_set_is_added_and_both_must_pass(monkeypatch, tmp_path):
    assert SRA.selected({SR: "ON"}) is True
    code, text, ran = script(monkeypatch, tmp_path, {SR: "ON"}, sr=sr_report())
    lines = text.splitlines()
    assert (code, ran) == (0, 1)
    assert lines[:7] == LEGACY_TEXT.splitlines()[:7]
    assert lines[7:15] == ["  %-34s PASS" % c for c in SRA.CAPS]
    assert lines[15:] == ["SIMULATED_STRANDED_RECOVERY_FILL=UNPROVEN", "SIMPLE_RULES_SCENARIOS=PASS",
                          "ADMISSION_PREFLIGHT=PASS"]
    bad = sr_report(fail=("sr_g_refuses_deeper_than_one_tick",))
    code, text, _ = script(monkeypatch, tmp_path, {SR: "ON"}, sr=bad)
    assert code == 1
    assert "  sr_g_refuses_deeper_than_one_tick  FAIL\n" in text
    assert text.endswith("SIMPLE_RULES_SCENARIOS=FAIL sr_g_refuses_deeper_than_one_tick\n"
                         "ADMISSION_PREFLIGHT=FAIL sr_g_refuses_deeper_than_one_tick\n")
    code, text, _ = script(monkeypatch, tmp_path, {SR: "ON"}, "--json", sr=bad)
    rep = json.loads(text)
    assert code == 1 and rep["ok"] is False and rep["capabilities"] == LEGACY["capabilities"]
    assert rep["simple_rules"]["capabilities"]["sr_g_refuses_deeper_than_one_tick"] == "FAIL"


def test_the_set_only_adds_failures(monkeypatch):
    # a failing six-scenario report stays failed however the set goes; its verdicts are not rewritten
    monkeypatch.setattr(SRA, "simulate", lambda e, **k: sr_report())
    rep = legacy()
    rep.update(capabilities=dict(rep["capabilities"], c_falling_accumulation="FAIL"),
               failures=["c_falling_accumulation"], ok=False)
    out = SRA.extend(rep, {SR: "ON"}, conservative_headroom="0.7604")
    assert out["ok"] is False and out["failures"] == ["c_falling_accumulation"]
    assert out["capabilities"]["c_falling_accumulation"] == "FAIL"
    # a reservation refusal inside the set fails the whole report under the existing name
    sr = sr_report()
    sr.update(reservation_refusals={"sr_stranded_taker": {"SHARED_RESERVATION": 1}}, ok=False)
    monkeypatch.setattr(SRA, "simulate", lambda e, **k: sr)
    out = SRA.extend(legacy(), {SR: "ON"}, conservative_headroom="0.7604")
    assert out["ok"] is False and out["failures"] == ["SHARED_RESERVATION_REFUSALS"]
    assert out["reservation_refusals"] == {"sr_stranded_taker": {"SHARED_RESERVATION": 1}}


def test_selector_on_while_research_only_is_refused_before_any_order(monkeypatch, tmp_path, settings):
    """The real readiness, nothing masked: while the selector is listed research-only (as it is today; the
    listing is restated here so this holds whatever the listing later says), every scenario of the set is
    refused at the start, the transport is never armed, no order is sent, and every line fails."""
    monkeypatch.setattr(X, "OPEN_EXPERIMENTS", tuple(dict.fromkeys(X.OPEN_EXPERIMENTS + (SR,))))
    env = dict(T.live_settings(settings), **{SR: "ON"})
    sr = SRA.simulate(env, conservative_headroom=".7604", workdir=str(tmp_path))
    assert sr["ok"] is False and set(sr["capabilities"].values()) == {"FAIL"}
    for name, run in sr["runs"].items():
        assert run["preflight"] == "FAILED" and run["orders"] == [] and run["sent"] == 0, name
        assert "BTC5M_RESEARCH_ONLY" in str(run["preflight_failed"]) and SR in str(run["preflight_failed"])
        assert run["transport_armed"] is False, run["transport_armed"]   # the window is watched disarmed
        assert all(p["ok"] is False and p["missing"][0] == "RUN_NOT_ADMITTED"
                   for p in run["simple_rules"]["predicates"].values())
    assert [f for f in sr["failures"] if f.startswith("RUN_FAILED:")] and len(sr["failures"]) == 12
    rep = SRA.extend(legacy(), env, conservative_headroom=".7604", workdir=str(tmp_path))
    assert rep["ok"] is False


def test_the_set_on_the_last_settings_once_the_selector_is_not_research_only(monkeypatch, tmp_path, settings):
    """What the set certifies when readiness admits the selector. The listing is lifted HERE ONLY (the one
    line a promotion would remove); the official script never does this. Real Session, real executor, the
    settings' own limits and permissions."""
    monkeypatch.setattr(X, "OPEN_EXPERIMENTS", tuple(e for e in X.OPEN_EXPERIMENTS if e != SR))
    env = dict(T.live_settings(settings), **{SR: "ON"})
    sr = SRA.simulate(env, conservative_headroom=".7604", workdir=str(tmp_path))
    detail = {n: {c: p["missing"] for c, p in r["simple_rules"]["predicates"].items() if not p["ok"]}
              for n, r in sr["runs"].items()}
    assert sr["failures"] == [] and sr["ok"] is True, (sr["failures"], detail)
    assert set(sr["capabilities"].values()) == {"PASS"}
    for run in sr["runs"].values():
        assert run["preflight"] == "PASSED" and run["maker_only"] is True and not run["refusals"].get(
            "SHARED_RESERVATION")
    # the same settings with the selector off never reach the set's predicates: no ACCUM_2S / rung record
    off = SRA.simulate(dict(env, **{SR: "OFF"}), conservative_headroom=".7604", workdir=str(tmp_path))
    assert off["capabilities"]["sr_f_accumulate_from_balanced"] == "FAIL"
    assert off["capabilities"]["sr_c_falling_side_rung"] == "FAIL"


# ---- the predicates on hand-made records: each must FAIL on the fault it exists for

BOOK = {"bid": D("0.49"), "ask": D("0.51")}


def send(side, price, *, t=5.0, post_only=True, book=BOOK, up="0", down="0", step=0, qty="0.50"):
    return {"cid": "c%s%s%s" % (side, price, t), "t": t, "side": side, "price": D(price), "qty": D(qty),
            "reason": "WINWIN_SEED" if post_only else "TAKER_OPEN_COMPLETE", "post_only": post_only,
            "inv": {"UP": {"qty": D(up), "cost": D("0")}, "DOWN": {"qty": D(down), "cost": D("0")}},
            "book": book, "step": step}


def step(t, sends=(), *, trace=None, book=BOOK, cancelled=0, reason=None):
    return {"t": t, "book": book, "sends": list(sends), "trace": trace or {}, "cancelled": cancelled,
            "inv": {"UP": {"qty": D("0"), "cost": D("0")}, "DOWN": {"qty": D("0"), "cost": D("0")}},
            "rows": [], "book_reason": reason}


def record(steps, stale=()):
    rec = SRA.Recorder(stale)
    rec.steps = list(steps)
    rec.sends = [s for st in steps for s in st["sends"]]
    rec.events = len(steps)
    return rec


def test_one_tick_under_is_exact():
    assert SRA.one_tick_under(send("UP", "0.48")) and SRA.one_tick_under(send("DOWN", "0.48"))
    assert not SRA.one_tick_under(send("UP", "0.47"))           # deeper
    assert not SRA.one_tick_under(send("UP", "0.49"))           # at the bid
    assert not SRA.one_tick_under(send("UP", "0.48", post_only=False))
    assert not SRA.one_tick_under(send("UP", "0.48", book={"bid": None, "ask": None}))
    assert not SRA.one_tick_under(send("UP", "0.48", book=None))    # sent outside any step
    assert SRA.side_bid("DOWN", {"bid": D("0.30"), "ask": D("0.32")}) == D("0.68")


def test_a_deeper_order_or_a_kept_outside_order_fails_the_refusal_line():
    good = record([step(0.0, [send("UP", "0.48"), send("DOWN", "0.48")])])
    assert SRA.p_no_deeper(good, {})["ok"] is True
    deep = record([step(0.0, [send("UP", "0.48"), send("DOWN", "0.45")])])
    r = SRA.p_no_deeper(deep, {})
    assert r["ok"] is False and r["missing"] == ["EVERY_POST_ONLY_ORDER_EXACTLY_ONE_TICK_UNDER_ITS_BID"]
    kept = record([step(0.0, [send("UP", "0.48")]),
                   step(5.0, trace={"resting": [{"side": "UP", "verdict": "OUTSIDE", "then": "KEPT"}]})])
    assert SRA.p_no_deeper(kept, {})["missing"] == ["NO_ORDER_FOUND_OUTSIDE_THE_TICK_IS_KEPT"]
    assert SRA.p_no_deeper(record([step(0.0)]), {})["missing"] == ["POST_ONLY_ORDERS_WERE_SENT"]
    # the strand part needs the out-of-reach looks to exist: none here
    assert "COMPLETION_ONLY_REACHABLE_DEEPER_FOR_10_LOOKS" in SRA.p_no_deeper(good, {}, strand=True)["missing"]


def test_an_order_or_a_cancel_on_a_stale_book_fails_the_stale_line():
    none = {"bid": None, "ask": None}
    why = {"why": {"R1": "BOOK_UNREADABLE"}}

    def run(**over):
        a = dict(book=none, reason=SRA.STALE_REASON, trace=why)
        s0 = step(0.0, **dict(a, **over.get("s0", {})))
        s1 = step(5.0, **a)
        fresh = step(12.0, [send("UP", "0.48", t=12.0, step=2), send("DOWN", "0.48", t=12.0, step=2)])
        return SRA.p_stale(record([s0, s1, fresh], stale=((0, 12),)), {})
    assert run()["ok"] is True
    assert run(s0={"sends": [send("UP", "0.48", t=0.0)]})["missing"] == ["NO_ORDER_SENT_ON_A_STALE_BOOK"]
    assert run(s0={"cancelled": 1})["missing"] == ["NO_CANCEL_ON_A_STALE_BOOK"]
    assert run(s0={"reason": None})["missing"] == ["STEP_BOOK_UNPRICED_AND_REASON_NAMED"]
    assert run(s0={"book": BOOK})["missing"] == ["STEP_BOOK_UNPRICED_AND_REASON_NAMED"]
    assert run(s0={"trace": {}})["missing"] == ["THE_RULE_NAMES_THE_REFUSAL"]
    silent = record([step(0.0, book=none, reason=SRA.STALE_REASON, trace=why),
                     step(5.0, book=none, reason=SRA.STALE_REASON, trace=why), step(12.0)], stale=((0, 12),))
    assert SRA.p_stale(silent, {})["missing"] == ["OPENING_SENT_ON_THE_FIRST_FRESH_BOOK"]
    assert "STALE_INTERVALS_SCRIPTED" in SRA.p_stale(record([step(0.0)]), {})["missing"]


def row(side, price, qty, filled, state="FILLED", post_only=True):
    return {"client_order_id": "r", "side": side, "price": price, "qty": qty, "filled_qty": filled,
            "filled_cost": str(D(filled) * D(price)), "state": state, "post_only": post_only,
            "reason": "WINWIN_SEED"}


@pytest.mark.parametrize("pend, want", [
    ([("UP", "0.46", "0.02"), ("DOWN", "0.50", "0.02")], True),      # the smallest two-sided add: room 0.01
    ([("UP", "0.46", "0.03"), ("DOWN", "0.50", "0.03")], False),     # one leg alone would cost 0.015 > 0.01
    ([], True),
])
def test_retention_arithmetic_agrees_with_the_executors_rule(pend, want):
    """The set recomputes STRICT retention itself; here that arithmetic is held against the production
    function on the same position (a 0.50/0.50 pair at 0.96: floor 0.02, half retained)."""
    rows = [row("DOWN", "0.48", "0.50", "0.50"), row("UP", "0.48", "0.50", "0.50")]
    rows += [row(s, px, q, "0", state="LIVE") for s, px, q in pend]
    mine = SRA.retention_ok(rows, D("0.5"))
    qty = {"UP": D("0.50"), "DOWN": D("0.50")}
    cost = {"UP": D("0.24"), "DOWN": D("0.24")}
    fills = [("DOWN", D("0.50"), D("0.24")), ("UP", D("0.50"), D("0.24"))]
    prod = DI.retention(qty, cost, [(s, D(q), D(px), D("0")) for s, px, q in pend], fills,
                        {"retention": "STRICT", "retain_frac": D("0.5")})
    assert mine["ok"] is prod["ok"] is want
    assert D(mine["worst_reserved"]) == D(prod["worst_reserved"]) and D(mine["required"]) == D(prod["required"])


def test_retention_is_not_claimed_without_a_protected_position_or_with_a_crossing_fill():
    assert SRA.retention_ok([row("UP", "0.48", "0.50", "0.50")], D("0.5"))["why"] == "NOT_PROTECTED"
    loss = [row("UP", "0.52", "0.50", "0.50"), row("DOWN", "0.52", "0.50", "0.50")]
    assert SRA.retention_ok(loss, D("0.5"))["ok"] is False
    cross = [row("UP", "0.48", "0.50", "0.50"), row("DOWN", "0.48", "0.50", "0.50", post_only=False)]
    assert SRA.retention_ok(cross, D("0.5"))["why"] == "CROSSING_FILL_NOT_COVERED"


def test_an_unadmitted_or_empty_record_passes_nothing():
    rec = SRA.Recorder()
    for name in SRA.SCENARIOS:
        got = SRA.predicates(name, rec, {"L5_BTC5M_OPEN_QTY": "0.50"})
        assert got and all(p["ok"] is False and p["missing"] for p in got.values()), name
