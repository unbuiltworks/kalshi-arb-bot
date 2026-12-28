"""independent_v1: the stable-quote rule (also after a restart), the venue-rejection backoff, cancels
that are paced and never abandoned, the unresolved-order refusal of the next window, and the holdings
grade G18. Offline only: the production Session and executor on the simulated venue (IA.run through the
deadline file's `window`, and the multi-window campaign driver for a process that dies and comes back).
Every rule has a negative control: the same run with the rule switched off shows the unsafe behaviour.

The cancel pacing, the per-deadline attempts, the late-start cancel and the deadline record are pinned in
tests/test_l5_btc5m_independent_cancel_deadlines.py; the strategy rules also run as admission scenarios
(ia_reject_post_only, ia_reject_once, ia_quote_moving) with grades G18 and G19."""
import datetime as dt
import json
import pathlib
import urllib.error
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from src import l5_btc5m_execution as X
from src import l5_pmus_transport as PT
from tests import l5_btc5m_independent_admission as IA
from tests import test_l5_btc5m_independent_cancel_deadlines as CD

T = CD.T
UTC = dt.timezone.utc
BASE = [(0, .50), (5, .50), (7, .50), (10, .47), (60, .47), (65, .45), (70, .45), (75, .45), (80, .45)]


# ------------------------------------------------------------------ 1. the stable quote, at the open

def test_the_constants_are_named_and_the_first_quote_of_a_window_sends_nothing(monkeypatch, tmp_path):
    assert X.INDEPENDENT_QUOTE_STABLE_S == 1.0 and X.QUOTE_NOT_STABLE == "QUOTE_NOT_STABLE"
    rec = CD.window(monkeypatch, tmp_path, CD.P259)
    assert rec["log"][0] == (0.0, 0, 0, "QUOTE_NOT_STABLE", [])
    assert rec["orders"][0] == (5.0, "UP", "0.10", "START")
    # the withheld step spent nothing: no ledger row, no abort, no cap slot (two rows, two venue orders)
    assert [(x["vid"], x["abort"]) for x in rec["rows"]] == [("v1", None), ("v2", None)]
    assert rec["grade"] == []


def test_control_without_the_stable_rule_the_first_quote_is_sent_on(monkeypatch, tmp_path):
    monkeypatch.setattr(X, "independent_quote_obs_stable", lambda obs: True)
    rec = CD.window(monkeypatch, tmp_path, CD.P259)
    assert rec["orders"][0] == (0.0, "UP", "0.10", "START")


def _quote(ex, bid, frame, t):
    book = {"bid": D(bid), "ask": D(bid) + D("0.02"), X.INDEPENDENT_QUOTE_FRAME_KEY: (frame, None)}
    q = ex._independent_quote("m", book, [], dt.datetime.fromtimestamp(1_800_000_000 + t, UTC))  # noqa: SLF001
    return q["stable"]["UP"]


def test_the_same_frame_twice_a_young_frame_and_a_moved_bid_are_not_stable(tmp_path):
    ex = X.Btc5mExecutor(None, str(tmp_path / "ledger.json"))
    assert _quote(ex, "0.48", 7, 0.0) is False                         # the first frame
    assert _quote(ex, "0.48", 7, 5.0) is False                         # THE SAME FRAME read twice, 5 s apart
    assert _quote(ex, "0.48", 8, 5.5) is True                          # a distinct frame, 5.5 s after the first
    ex = X.Btc5mExecutor(None, str(tmp_path / "ledger2.json"))
    assert _quote(ex, "0.48", 7, 0.0) is False
    assert _quote(ex, "0.48", 8, 0.99) is False                        # distinct, but under 1.0 s apart
    assert _quote(ex, "0.48", 9, 1.0) is True                          # 1.0 s: stable
    assert _quote(ex, "0.45", 10, 2.0) is False                        # the bid moved: a new run
    assert _quote(ex, "0.45", 11, 3.0) is True
    assert _quote(ex, "0.45", None, 4.0) is False                      # an unreadable frame: never stable
    ex._if_quote["reset"] = True                                       # noqa: SLF001  (a pre-send abort)
    assert _quote(ex, "0.45", 12, 9.0) is False                        # the observation starts over


def test_the_final_check_at_place_refuses_an_unstable_quote_by_name(tmp_path):
    ex = X.Btc5mExecutor(None, str(tmp_path / "ledger.json"))
    src = open(X.__file__).read()
    assert "FINAL_QUOTE_NOT_STABLE" in src
    body = src[src.index("def _independent_final_fault"):]
    body = body[:body.index("\n    def ", 10)]
    assert "FINAL_QUOTE_NOT_STABLE" in body and "independent_quote_obs_stable" in body and '"PLACE"' in body
    del ex


def test_final_check_refusal_spends_no_row_and_no_cap_slot(monkeypatch, tmp_path):
    """The planner is told the quote is stable; the executor's own final check at PLACE is not fooled
    (it reads the executor's observation run): nothing reaches the venue at 0 s, and the refusal leaves no
    ledger row, no abort and no cap slot. The opening still goes out at 5 s."""
    real = X.Btc5mExecutor._independent_quote                                             # noqa: SLF001

    def lying(self, market, book, orders, now, step=True):
        q = real(self, market, book, orders, now, step)
        if step:
            q["stable"] = {s_: True for s_ in q["stable"]}             # what the send gate reads
        return q
    monkeypatch.setattr(X.Btc5mExecutor, "_independent_quote", lying)
    rec = CD.window(monkeypatch, tmp_path, CD.P259)
    assert [o for o in rec["orders"] if o[0] < 5.0] == []
    first = rec["log"][0]
    assert first[0] == 0.0 and first[1] == 0 and any("FINAL_QUOTE_NOT_STABLE" in str(x) for x in first[4]), first
    assert rec["orders"][0] == (5.0, "UP", "0.10", "START")
    assert [(x["vid"], x["abort"]) for x in rec["rows"]] == [("v1", None), ("v2", None)]


# ------------------------------------------------------------------ 1. the stable quote, after a restart

def _camp(tmp_path, rows, fault=None, stale=(), script=None):
    from tests import test_l5_btc5m_simple_rules_windows as W
    w = W.window(IA._rows(rows), touch=True, settle="UP", script=script)                 # noqa: SLF001
    if stale:
        w["rows"] = [tuple(list(r[:5]) + ["99"]) if r[0] in stale else r for r in w["rows"]]
    out = W.campaign(pathlib.Path(tmp_path), IA.campaign_arm(T.env()), [w], fault=fault)
    return {"orders": [(o["t"], o["side"], str(o["qty"]), o["oid"]) for o in out["orders"]],
            "steps": {s["t"]: (s.get("why"), s.get("resting")) for s in out["steps"] if s["tag"] == "step"},
            "rows": [(r.get("venue_order_id"), str(r["qty"]), str(r["filled_qty"]), r["state"])
                     for r in out["windows"][0]["rows"]],
            "crash": "crash" in out, "out": out}


RESTARTS = {
    # name: (crash before the step at, stale rows, first send at or after the restart, its time without it)
    "flat": (5, (), 7.0, 5.0),                       # nothing held, nothing resting; the opening was due
    "one_side_held_after_a_full_fill": (70, (), 75.0, 70.0),
    "a_fill_landed_while_down": (10, (), 70.0, 70.0),      # the opening (resting at the crash) fills meanwhile
    "stale_steps_then_restart": (75, (65, 70), 80.0, 70.0),
}


@pytest.mark.parametrize("name", sorted(RESTARTS))
def test_a_restarted_process_sends_nothing_on_its_first_quote(tmp_path, name):
    crash_at, stale, first_after, _ = RESTARTS[name]
    r = _camp(tmp_path, BASE, (0, "crash", crash_at), stale)
    assert r["crash"]
    # the first step of the new process sends nothing, whatever the dead one had observed
    assert not [o for o in r["orders"] if o[0] == float(crash_at)]
    after = [o for o in r["orders"] if o[0] >= crash_at]
    assert after and after[0][0] == first_after
    if first_after != crash_at + 0 and name != "a_fill_landed_while_down":
        assert r["steps"][float(crash_at)][0] == "QUOTE_NOT_STABLE"
    # nothing duplicated: two orders in all, distinct venue ids, the opening's fill booked once
    assert [o[3] for o in r["orders"]] == ["v1", "v2"]
    assert r["rows"][0] == ("v1", "0.10", "0.10", "FILLED") and len(r["rows"]) == 2


def test_a_resting_order_is_found_by_its_exact_id_after_a_restart_kept_and_not_sent_again(tmp_path):
    r = _camp(tmp_path, BASE, (0, "crash", 7))
    assert r["crash"] and [o[:3] + (o[3],) for o in r["orders"]][0] == (5.0, "UP", "0.10", "v1")
    # at the first step of the new process the 5 s order is still resting, untouched; nothing is sent
    assert r["steps"][7.0][1] == [("UP", "0.48", "0.10", False)]
    assert not [o for o in r["orders"] if 5.0 < o[0] < 70.0]
    assert r["rows"] == [("v1", "0.10", "0.10", "FILLED"), ("v2", "0.10", "0", "CANCELLED")]


def test_control_without_the_stable_rule_a_restarted_process_sends_on_its_first_quote(tmp_path, monkeypatch):
    """With the rule off a process sends on the first quote it sees: the new process's first quote of the
    window (crash before the 0 s step) and its first quote at a new price (crash before the 65 s step).
    With the rule on, the same two restarts send nothing at that step."""
    for crash_at in (0, 65):
        on = _camp(tmp_path / ("on%d" % crash_at), BASE, (0, "crash", crash_at))
        assert on["crash"] and not [o for o in on["orders"] if o[0] == float(crash_at)]
    monkeypatch.setattr(X, "independent_quote_obs_stable", lambda obs: True)
    for crash_at in (0, 65):
        off = _camp(tmp_path / ("off%d" % crash_at), BASE, (0, "crash", crash_at))
        assert off["crash"] and [o for o in off["orders"] if o[0] == float(crash_at)], off["orders"]


# ------------------------------------------------------------------ 2. the venue-rejection backoff

def _scenario(tmp_path, name):
    res = IA.simulate(T.env(), workdir=str(tmp_path), only=[name], campaign=False)
    return res["runs"][name], res["capabilities"].get(name), res["failures"]


def test_two_rejections_are_ten_seconds_apart_and_end_the_windows_new_risk(tmp_path):
    assert X.INDEPENDENT_REJECT_DELAYS_S == (10.0, 20.0)
    assert X.INDEPENDENT_REJECT_LIMIT == {X.CYCLE_RISK: 2, X.CYCLE_REDUCE: 3}
    r, cap, fails = _scenario(tmp_path, "ia_reject_post_only")
    assert cap == "PASS" and fails == []
    sends = [o["t"] for o in r["orders"]]
    assert len(sends) == 2 and sends[1] - sends[0] >= 10.0
    whys = {l["why"] for l in r["if"]["log"]} | {str(x) for l in r["if"]["log"] for x in l["refused"]}
    assert any(X.VENUE_REJECT_BACKOFF in w for w in whys) and any(X.VENUE_REJECT_LIMIT in w for w in whys)


def test_control_without_the_backoff_a_rejecting_venue_is_sent_to_again_and_the_verdict_fails(tmp_path,
                                                                                               monkeypatch):
    monkeypatch.setattr(X, "independent_reject_hold", lambda *a, **k: None)
    r, cap, fails = _scenario(tmp_path, "ia_reject_post_only")
    sends = [o["t"] for o in r["orders"]]
    assert cap != "PASS" and fails
    assert len(sends) > 2 or sends[1] - sends[0] < 10.0


def _row(i, at, *, klass=None, state="CANCELLED", filled="0", asked=False, abort=None):
    r = {"market": "m", "post_only": True, "client_order_id": "c%02d" % i, "state": state,
         "filled_qty": filled, "cancel_requested": asked,
         "created_at": dt.datetime.fromtimestamp(1_800_000_000 + at, UTC).isoformat(),
         "venue_ended_at": dt.datetime.fromtimestamp(1_800_000_000 + at, UTC).isoformat()}
    if klass:
        r[X.CYCLE_CLASS_KEY] = klass
    if abort:
        r["presend_abort"] = {"why": abort, "refused_at_s": str(1_800_000_000 + at)}
        r.update(venue_order_id=None, filled_cost="0")
    return r


def _hold(rows, klass, at):
    # read from a JSON round trip of the rows: what a restarted process would read from its ledger
    rows = json.loads(json.dumps({r["client_order_id"]: r for r in rows}))
    return X.independent_reject_hold(rows, "m", klass, dt.datetime.fromtimestamp(1_800_000_000 + at, UTC))


def test_the_backoff_is_read_from_the_ledger_rows_alone_10s_then_20s_then_the_limit():
    one = [_row(1, 100)]
    assert _hold(one, X.CYCLE_RISK, 109.9) == X.VENUE_REJECT_BACKOFF
    assert _hold(one, X.CYCLE_RISK, 110.0) is None
    assert _hold(one, X.CYCLE_REDUCE, 109.9) == X.VENUE_REJECT_BACKOFF     # a cover waits out the delay too
    two = one + [_row(2, 110)]
    assert _hold(two, X.CYCLE_RISK, 500.0) == X.VENUE_REJECT_LIMIT         # new risk: over for the window
    assert _hold(two, X.CYCLE_REDUCE, 129.9) == X.VENUE_REJECT_BACKOFF     # 20 s after the second
    assert _hold(two, X.CYCLE_REDUCE, 130.0) is None                       # a cover may still go
    # covers get three
    cov = [_row(i, 100 + 30 * i, klass=X.CYCLE_REDUCE) for i in range(2)]
    assert _hold(cov, X.CYCLE_REDUCE, 500.0) is None
    assert _hold(cov + [_row(2, 160, klass=X.CYCLE_REDUCE)], X.CYCLE_REDUCE, 500.0) == X.VENUE_REJECT_LIMIT
    # REBASELINED (stricter). WAS: a zero-fill row cancelled at OUR request ended the run. NOW it neither
    # counts nor ends the run (a rejection read late cannot be told from a rest); only a fill or an order
    # still open ends it
    def run_of(rows):
        return X.independent_reject_state({r["client_order_id"]: r for r in rows}, "m")["run"][X.CYCLE_RISK]
    asked = one + [_row(2, 120, asked=True)]
    assert run_of(asked) == 1
    assert _hold(asked + [_row(3, 130)], X.CYCLE_RISK, 500.0) == X.VENUE_REJECT_LIMIT
    for ends in (_row(2, 120, state="FILLED", filled="0.10"), _row(2, 120, state="LIVE"),
                 _row(2, 120, asked=True, filled="0.04")):
        assert run_of(one + [ends]) == 0
        assert _hold(one + [ends, _row(3, 130)], X.CYCLE_RISK, 500.0) is None
    # a row the venue names REJECTED is a rejection even when a cancel of ours was asked first
    late = [dict(_row(i, 100 + 10 * i, asked=True), venue_state="ORDER_STATE_REJECTED") for i in range(2)]
    assert run_of(late[:1]) == 1 and _hold(late[:1], X.CYCLE_RISK, 109.9) == X.VENUE_REJECT_BACKOFF
    assert _hold(late, X.CYCLE_RISK, 500.0) == X.VENUE_REJECT_LIMIT
    # a preview refusal counts as a rejection; another pre-send abort does not
    assert _hold([_row(1, 100, abort=X.INDEPENDENT_PREVIEW_REFUSED)], X.CYCLE_RISK, 105.0) == X.VENUE_REJECT_BACKOFF
    assert _hold([_row(1, 100, abort="PRESEND_BOOK_STALE")], X.CYCLE_RISK, 105.0) is None
    # a rejection whose time cannot be read holds (fail closed)
    bad = dict(_row(1, 100), created_at=None, venue_ended_at=None)
    assert _hold([bad], X.CYCLE_RISK, 9999.0) == X.VENUE_REJECT_BACKOFF


def _late_read_rejections(monkeypatch, tmp_path, path, lag_s=7.0):
    """The venue rejects every post-only order, but the exact-order read shows it OPEN for the first
    `lag_s` seconds, so a cancel of ours is asked before any read shows the rejection."""
    from tests import l5_btc5m_admission_check as A
    from tests import l5_btc5m_inventory_first_admission as IFA
    from tests import test_l5_btc5m_winwin_live_fix2 as F
    real = A.run_scenario
    box = {}

    def run_scenario(env_, name_, points, **k):
        prepare0 = k.get("prepare")

        def prepare(sim):
            box["sim"] = sim
            v = sim.venue
            sub0, ord0 = v.submit, v.order
            born = {}

            def now():
                return sim.clock() - F.T0.timestamp()

            def submit(intent):
                out = sub0(intent)
                oid = str(out.get("order_id"))
                v.retired.add(oid)
                born[oid] = now()
                return out

            def order(oid):
                row = ord0(oid)
                if oid in born and "CANCEL" in row["state"]:
                    row = dict(row, state="ORDER_STATE_OPEN" if now() - born[oid] < lag_s
                               else "ORDER_STATE_REJECTED")
                return row
            v.submit, v.order = submit, order
            if prepare0:
                prepare0(sim)
        k["prepare"] = prepare
        return real(env_, name_, points, **k)
    monkeypatch.setattr(A, "run_scenario", run_scenario)
    r = IA.run(IFA.lane_env(T.env()), "late_reject", path, workdir=str(tmp_path), settle="0")
    rows = [x for x in box["sim"].ex._ledger["orders"].values() if x.get("market") == F.M0]   # noqa: SLF001
    whys = {str(l["why"]) for l in r["if"]["log"]} | {str(x) for l in r["if"]["log"] for x in l["refused"]}
    return r, rows, whys


@pytest.mark.parametrize("path", ["reversal", "flat"])
def test_a_rejection_read_only_after_our_own_cancel_still_counts(monkeypatch, tmp_path, path):
    """WAS (reproduced, cases R9lag / R10lagflat): with the rejection visible only 7 s after the send,
    each step cancelled first, the row was booked with cancel_requested set, and the run was reset: 4
    new-risk sends at 5, 15, 25, 35 s and no backoff reason in the whole window. NOW: two, then the limit."""
    pts = IA.SINGLE_REV if path == "reversal" else IA.lin([(0, .50), (300, .50)])
    r, rows, whys = _late_read_rejections(monkeypatch, tmp_path, pts)
    sends = [o["t"] for o in r["orders"]]
    assert rows and all(x.get("cancel_requested") and "REJECT" in str(x.get("venue_state")) for x in rows), rows
    assert len(sends) == 2 and sends[1] - sends[0] >= 10.0, sends
    assert any(X.VENUE_REJECT_LIMIT in w for w in whys)


def test_control_without_the_backoff_the_late_read_rejections_run_to_the_cap(monkeypatch, tmp_path):
    monkeypatch.setattr(X, "independent_reject_hold", lambda *a, **k: None)
    r, _rows, whys = _late_read_rejections(monkeypatch, tmp_path, IA.SINGLE_REV)
    assert len(r["orders"]) == 4 and not any("VENUE_REJECT" in w for w in whys)


def _preview(monkeypatch, tmp_path, case):
    """The REAL PmusTransport.submit / _request for the opening order, on an in-memory HTTP stub."""
    seen = {"n": 0, "paths": [], "posted": 0, "sim": None}

    def pre(sim, t):
        if seen["sim"] is not None:
            return
        seen["sim"] = sim
        venue = sim.venue
        fake_submit = venue.submit

        def submit(intent):
            seen["n"] += 1
            if seen["n"] != 1:
                return fake_submit(intent)

            def send(method, path, body, base):
                seen["paths"].append(path)
                if path == "/v1/order/preview":
                    if case == "preview_400":
                        raise urllib.error.HTTPError("http://venue.invalid" + path, 400, "Bad Request", {}, None)
                    if case == "preview_throttled":
                        raise PT.VenueThrottled("synthetic cool-off")
                    if case == "preview_500":
                        raise urllib.error.HTTPError("http://venue.invalid" + path, 500, "Server Error", {}, None)
                    if case == "preview_timeout":
                        raise TimeoutError("synthetic preview timeout")
                    return {"order": dict(body["request"])}
                seen["posted"] += 1
                raise TimeoutError("synthetic acknowledgment timeout")
            venue.series = "BTC5M"
            venue.market_slug = intent["market"]
            venue._require_armed = lambda: None                                           # noqa: SLF001
            venue.limiter = SimpleNamespace(before=lambda **kw: None, on_success=lambda: None,
                                            on_429=lambda: None)
            venue.http = SimpleNamespace(request=send)
            venue._request = lambda *a, **k: PT.PmusTransport._request(venue, *a, **k)    # noqa: SLF001
            return PT.PmusTransport.submit(venue, intent)
        venue.submit = submit
    rec = CD.window(monkeypatch, tmp_path, CD.P259, pre=pre)
    rec["seen"] = seen
    rec["full"] = [dict(r) for r in seen["sim"].ex._ledger["orders"].values()]            # noqa: SLF001
    return rec


@pytest.mark.parametrize("case", ["preview_400", "preview_throttled"])
def test_a_preview_refused_before_any_order_post_is_a_pre_send_abort_not_an_uncertain_send(monkeypatch, tmp_path,
                                                                                         case):
    rec = _preview(monkeypatch, tmp_path, case)
    assert rec["seen"]["paths"] == ["/v1/order/preview"] and rec["seen"]["posted"] == 0
    first = rec["full"][0]
    assert X._confirmed_abort(first) and first["presend_abort"]["why"] == X.INDEPENDENT_PREVIEW_REFUSED  # noqa: SLF001
    assert first["venue_order_id"] is None and first["state"] == "CANCELLED"
    assert not [r for r in rec["full"] if r.get("uncertain_reason")]
    assert not getattr(rec["seen"]["sim"].ex, "halted_reason", None)
    # it backs off like a rejection: nothing for 10 s, then the opening goes out
    sent = [o for o in rec["orders"]]
    assert sent and sent[0][0] >= 15.0 and sent[0][1:] == ("UP", "0.10", "START")
    assert any(X.VENUE_REJECT_BACKOFF in (str(l[3]) + str(l[4])) for l in rec["log"] if 5.0 < l[0] < 15.0)


@pytest.mark.parametrize("case", ["preview_500", "preview_timeout", "post_timeout"])
def test_a_genuinely_uncertain_send_stays_uncertain(monkeypatch, tmp_path, case):
    rec = _preview(monkeypatch, tmp_path, case)
    assert rec["seen"]["posted"] == (1 if case == "post_timeout" else 0)
    first = rec["full"][0]
    assert first.get("uncertain_reason") and not X._confirmed_abort(first)               # noqa: SLF001
    assert not [r for r in rec["full"] if (r.get("presend_abort") or {}).get("why") == X.INDEPENDENT_PREVIEW_REFUSED]


# ------------------------------------------------------------------ 3. cancels: paced, never abandoned

def test_nothing_new_is_sent_while_a_cancel_is_unconfirmed_and_the_step_does_not_call_it_cancelled(monkeypatch,
                                                                                                  tmp_path):
    """The 240 s cancel of the 0.10 add is acknowledged and ignored. Without the fault the 0.05 late clip
    goes out at 245 s; with it the 245 s step asks again and sends nothing, and the clip goes at 250 s."""
    box = {}

    def pre(sim, t):
        box["sim"] = sim
    ok = CD.window(monkeypatch, tmp_path / "ok", CD.P65)
    assert [o[0] for o in ok["orders"]] == [5.0, 65.0, 245.0]
    rec = CD.window(monkeypatch, tmp_path / "drop", CD.P65, pre=pre,
                    cancel_fault=lambda t, oid, n: "drop" if (oid == "v2" and n == 1) else None)
    assert [c for c in rec["cancels"] if c[1] == "v2"] == [(240.0, "v2", "drop"), (245.0, "v2", None)]
    assert [o[0] for o in rec["orders"]] == [5.0, 65.0, 250.0]
    steps = {round(e["t_in_window_s"]): e for e in box["sim"].session.events if e.get("kind") == "L5_BTC5M_STEP"}
    assert steps[240]["cancelled"] == [] and len(steps[240]["cancel_pending"]) == 1     # asked, NOT cancelled
    assert len(steps[245]["cancelled"]) == 1 and steps[245]["cancel_pending"] == []      # read ended
    v2 = [r for r in box["sim"].ex._ledger["orders"].values() if r.get("venue_order_id") == "v2"][0]  # noqa: SLF001
    assert v2["cancel_attempts"] == 2 and v2["state"] == "CANCELLED"


def test_an_order_still_open_at_the_close_is_flagged_kept_and_refuses_the_next_window_until_read_ended(
        monkeypatch, tmp_path):
    box = {"take": False}

    def pre(sim, t):
        box["sim"] = sim
    rec = CD.window(monkeypatch, tmp_path, CD.P259, pre=pre,
                    cancel_fault=lambda t, oid, n: None if box["take"] else "drop")
    ind = rec["report"]["independent_close"]
    assert ind["flag"] == "UNRESOLVED" and rec["report"]["close"] == {"clean": False, "unresolved": ["v2"]}
    ex = box["sim"].ex
    row = [r for r in ex._ledger["orders"].values() if r.get("venue_order_id") == "v2"][0]   # noqa: SLF001
    assert row["state"] in X.OPEN and row["cancel_attempts"] == ind["unresolved"][0]["attempts"] >= 8
    # the NEXT window: the executor's own arming check and the resolver both refuse, by name
    nxt = "next-window"
    assert ex.independent_unresolved(nxt) == [X.UNRESOLVED_ORDER + ":" + CD.F.M0 + ":v2"]
    refused = ex.independent_resolve_earlier(nxt)
    assert refused["refusal"] == X.UNRESOLVED_ORDER + ":" + CD.F.M0 + ":v2"
    assert "independent_resolve_earlier" in open(CD.R.__file__).read()                   # Session.start
    # once the venue takes the cancel, ONE more attempt and an exact read clear it
    box["take"] = True
    box["sim"].clock.t += 20.0                                         # (the paced attempt is due again)
    cleared = ex.independent_resolve_earlier(nxt)
    assert cleared["refusal"] is None and ex.independent_unresolved(nxt) == []
    assert row["state"] == "CANCELLED"


def test_session_start_refuses_the_next_window_by_name_while_an_order_is_unresolved(monkeypatch, tmp_path):
    box = {}

    def pre(sim, t):
        box["sim"] = sim
    CD.window(monkeypatch, tmp_path, CD.P259, pre=pre, cancel_fault=lambda t, oid, n: "drop")
    sim = box["sim"]
    for k, v in CD._env().items():                                                       # noqa: SLF001
        monkeypatch.setenv(k, v)
    nxt = CD.R.Session(market="cpc-btc-updown-5m-2099-01-01-0000z", executor=sim.ex, transport=sim.venue,
                       root=str(tmp_path / "root2"), book_fn=lambda m: None,
                       p_fn=lambda *a: {"ok": True, "p_up": "0.5"}, risk_fn=sim.session.risk_fn,
                       halt_fn=sim.session.halt_fn, clock=sim.clock, sleep=sim.clock.sleep,
                       bounds_fn=lambda m: {"start": dt.datetime.fromtimestamp(sim.clock() + 5, UTC).isoformat(),
                                            "end": dt.datetime.fromtimestamp(sim.clock() + 305, UTC).isoformat(),
                                            "source": "VENUE"})
    out = nxt.start()
    assert out["ok"] is False and str(out["reason"]).startswith(X.UNRESOLVED_ORDER + ":"), out
    assert out.get("transport_armed") is False


# ------------------------------------------------------------------ 5. G18: ledger holdings vs granted

def test_g18_passes_on_a_clean_run_and_fails_by_name_when_the_ledger_holds_more_than_was_granted(monkeypatch,
                                                                                                tmp_path):
    rec = CD.window(monkeypatch, tmp_path, CD.P259)
    assert rec["grade"] == []
    r = rec["run"]
    lim = dict(CD.IFA._limits(CD._env()), pin=IA.pinned(CD._env()))                      # noqa: SLF001
    over = dict(r, **{"if": dict(r["if"], qty=dict(r["if"]["qty"], UP=D(str(r["if"]["qty"]["UP"])) * 2))})
    assert [g for g in IA.common(over, lim, IA.pinned(CD._env())) if g.startswith("G18_LEDGER_HOLDS_")
            and "_ABOVE_" in g]
    under = dict(r, **{"if": dict(r["if"], qty=dict(r["if"]["qty"], UP=D(0)))})
    assert [g for g in IA.common(under, lim, IA.pinned(CD._env())) if g.startswith("G18_LEDGER_HOLDS_")
            and "_BELOW_" in g]


def test_a_venue_read_that_reports_the_fill_twice_is_not_counted_twice(monkeypatch, tmp_path):
    """The venue's order read doubles the cumulative quantity of the filled opening (0.20 of a 0.10
    order). The production executor must not hold more than the venue granted: G18 stays quiet only if
    the ledger holds the 0.10."""
    box = {}

    def pre(sim, t):
        if "sim" in box:
            return
        box["sim"] = sim
        real = sim.venue.order

        def order(oid):
            row = real(oid)
            try:
                if oid == "v1" and D(str(row.get("cumQuantity", 0))) > 0:
                    row["cumQuantity"] = str(D(str(row["cumQuantity"])) * 2)
            except Exception:                                                             # noqa: BLE001
                pass
            return row
        sim.venue.order = order
    rec = CD.window(monkeypatch, tmp_path, CD.P259, pre=pre)
    held = D(str(rec["run"]["if"]["qty"]["UP"]))
    assert held <= D("0.10"), held
    assert not [g for g in rec["grade"] if g.startswith("G18_") and "_ABOVE_" in g]
