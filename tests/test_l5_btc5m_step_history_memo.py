"""L5_BTC5M_STEP_HISTORY_MEMO (research only, default off): offline tests.

The switch lets one `step()` reuse read-only figures it already derived from
the ledger until the part of the ledger they read changes. These tests hold it
to that: with it on, every step report, refusal, loss-check result and ledger
byte is what it is with it off; every kind of ledger change is seen by the
next read; a memo that misses a change is caught; off consults nothing; and
no live package can carry it.

Scenarios are the suite's own scripted sessions (simulated venue only).
"""
import copy
import datetime as dt
import hashlib
import json
import os
import re
import types
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_arming_package as PKG
from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_0140_recovery_retry as R0140
from tests import test_l5_btc5m_fast_ledger as H
from tests import test_l5_btc5m_fast_pair as FP
from tests import test_l5_btc5m_first_rung_session as FRS
from tests import test_l5_btc5m_integrated_accumulation as IA
from tests import test_l5_btc5m_preclaim_quote as P
from tests import test_l5_btc5m_retention_controls as RC
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_experiment_policy as POLICY
from tests.test_l5_btc5m_retention_controls import lane, maker, settings  # noqa: F401

ENV = X.STEP_HISTORY_MEMO_ENV
EX = X.Btc5mExecutor
NOW = dt.datetime(2026, 12, 23, 19, 11, tzinfo=dt.timezone.utc)

#: read-only figures the memo serves or feeds: recorded, and in a checked run
#: recomputed without the memo at every call
READS = ("pending_worst_case_usd", "day_settled_pnl", "settled_history",
         "live_orders", "_resting", "_seq", "_cancel_pending", "_order_class",
         "_profit_lock_state")
#: loss checks and the order path: recorded only (they are not repeatable)
CHECKS = ("_reservation_cap", "_scaled_loss_fault", "market_worst_loss",
          "_winwin_set_precheck", "_place", "sync_reservation", "settle")
#: wall-clock measurements and per-run directories: the only things allowed
#: to differ between two runs of one scenario
VOLATILE = ("latency", "timing", "read_s", "elapsed_s", "wall_s", "rtt_s",
            "duration_s", "age_s", "book_age_s", "t_send_unix")


class Stale(AssertionError):
    pass


def plain(v, roots=()):
    """A JSON-ready copy without clocks or run directories."""
    if isinstance(v, dict):
        return {str(k): plain(x, roots) for k, x in v.items()
                if not (isinstance(k, str) and (k in VOLATILE or k.endswith("_us")))}
    if isinstance(v, (list, tuple, set, frozenset)):
        out = [plain(x, roots) for x in v]
        return sorted(out, key=repr) if isinstance(v, (set, frozenset)) else out
    if isinstance(v, (str, int, bool, type(None))):
        if isinstance(v, str):
            for r in roots:
                v = v.replace(r, "<run>")
            v = re.sub(r"run-[A-Za-z0-9_]{6,}|integ\d+", "run-X", v)
        return v
    if isinstance(v, float):
        return v
    return re.sub(r" at 0x[0-9a-f]+", "", "%s:%s" % (type(v).__name__, v))


class Recorder:
    """Class-level probes on the executor for one run of one scenario."""

    def __init__(self, mp, roots=(), check=False, by_order=False):
        self.events, self.roots, self.check = [], tuple(str(r) for r in roots), check
        self.by_order = by_order
        self.memos, self.checked, self.exes = [], 0, []
        for name in READS + CHECKS + ("step",):
            mp.setattr(EX, name, self._probe(name, getattr(EX, name)))

    def _call(self, fn, ex, a, k):
        try:
            return "ok", fn(ex, *a, **k)
        except Exception as exc:                               # noqa: BLE001
            return "raised", exc

    def _probe(self, name, fn):
        rec = self

        def probe(ex, *a, **k):
            hm = ex.__dict__.get("_hist_memo")
            if hm is not None and hm not in rec.memos:
                rec.memos.append(hm)
            if ex not in rec.exes:
                rec.exes.append(ex)
            args = plain([a, k], rec.roots) if name != "step" else None
            how, out = rec._call(fn, ex, a, k)
            if rec.check and name in READS and hm is not None and hm.depth > 0:
                depth, hm.depth = hm.depth, 0          # the same call, memo out of force
                try:
                    how2, ref = rec._call(fn, ex, a, k)
                finally:
                    hm.depth = depth
                rec.checked += 1
                got, want = (plain([how, repr(out) if how == "raised" else out]),
                             plain([how2, repr(ref) if how2 == "raised" else ref]))
                if got != want:
                    raise Stale("%s%r: memo %s, ledger %s" % (name, a, got, want))
            new = [[name, args, how, plain(
                repr(out) if how == "raised" else out, rec.roots)]]
            if name in ("step", "_place", "settle"):
                new.append(["ledger", json.dumps(ex._ledger, sort_keys=True)])
            if rec.by_order:
                ids = venue_ids_by_order(ex._ledger["orders"])
                new = [[e[0], ids(e[1])] if e[0] == "ledger"
                       else json.loads(ids(json.dumps(e))) for e in new]
            for e in new:
                if e[0] == "ledger":               # every byte of it, as one digest
                    e[1] = hashlib.sha256(e[1].encode()).hexdigest()
            rec.events.extend(new)
            if how == "raised":
                raise out
            return out
        probe.__name__ = name
        return probe

    @property
    def hits(self):
        return sum(m.hits for m in self.memos)

    @property
    def broken(self):
        return [m.broken for m in self.memos if m.broken]


def files(root, by_order=False):
    """Every durable file a run left, by relative name: ledgers byte for byte."""
    out = {}
    for base, _, names in os.walk(str(root)):
        for n in names:
            p = os.path.join(base, n)
            rel = re.sub(r"run-[A-Za-z0-9_]{6,}|integ\d+", "run-X", os.path.relpath(p, str(root)))
            with open(p, "rb") as fh:
                raw = fh.read()
            if n.endswith("ledger.json") or b'"orders"' in raw[:4096]:
                if by_order:
                    raw = venue_ids_by_order(json.loads(raw)["orders"])(
                        raw.decode()).encode()
                out[rel] = hashlib.sha256(raw).hexdigest()
    return out


def venue_ids_by_order(rows):
    """The scripted venue numbers orders as they arrive, and the two legs of
    a fast pair are in flight together, so v1 / v2 can swap between two runs
    of the same script. Name each venue id after the order it belongs to,
    within the one ledger that holds it."""
    names = {str(r["venue_order_id"]): "venue-of-" + coid
             for coid, r in rows.items() if r.get("venue_order_id")}
    return lambda text: re.sub(
        r'(?<=")v\d+(?=")', lambda m: names.get(m.group(0), m.group(0)), text)


# ------------------------------------------------------------- scenarios
# Each drives the production Session / executor on the scripted venue and
# keeps its own assertions. (tmp directory, settings, monkeypatch) -> anything.

def _session(fn, *a, **k):
    return lambda tmp, st, mp: fn(tmp, st, *a, **k)


def _fixture_free(fn, *a, **k):
    return lambda tmp, st, mp: fn(tmp, mp, *a, **k)


def _restart_reload(tmp, st, mp):
    """A ledger written by one executor and read back by the next, then a
    settlement: the restart path with real rows."""
    ex, path = H.load(tmp, mp)
    seen = [ex.live_orders(), ex.pending_settlement(), ex.settled_history()]
    again = EX(ex.transport, path, ex.params, ex._now_fn, ex.max_live_orders)
    seen += [again.live_orders(), again.pending_settlement(),
             again.pending_worst_case_usd(), again.day_settled_pnl(NOW)]
    return plain(seen)


SCENARIOS = {
    # opening pair prepared and sent; late move re-priced with new claims
    "pair_sent_after_reprice": _fixture_free(
        FP.test_late_move_reprices_both_with_new_claims_before_preview),
    "pair_reprice_before_claim": _fixture_free(
        P.test_reprice_before_any_claim, "ON", 2),
    # pair withheld at the final check; second move never retried
    "pair_withheld": _fixture_free(
        P.test_final_check_still_refuses_and_no_recursive_retry),
    "pair_second_move": _fixture_free(FP.test_second_move_never_uses_another_retry),
    # the 01:40Z window: pair, fills, maker bid, cancels, one recovery taker
    "live_window": _session(R0140.test_live_window_is_reproduced),
    "recovery_taker_fills": _session(
        R0140.test_retry_with_fresh_quote_third_order_fills),
    "fill_races_cancel": _session(
        R0140.test_fill_that_races_the_cancel_is_not_retried),
    "restart_mid_recovery": _session(
        R0140.test_restart_between_the_dead_order_and_the_retry),
    # accumulation: adds, completions, settlement
    "accumulation_reversals": _session(FRS.session, FRS.REVERSALS),
    "accumulation_static": _session(
        FRS.test_static_book_keeps_one_order_without_churn),
    "retention_restart": _session(RC.test_flat_zero_stop_survives_restart),
    # the integrated accumulation ladder: partial fills, a raced cancel, fees
    "ladder_partial_raced_cancel": _fixture_free(
        IA.test_paired_open_reversals_partial_and_raced_cancel_causal_ladder_on),
    "ladder_venue_fees": _fixture_free(
        IA.test_venue_fees_are_counted_once_in_the_payoff_vector),
    "restart_reload": _restart_reload,
}


#: the fast opening pair needs both legs in flight at once (each waits for
#: the other's preview); its scripted venue numbers orders repeatably
PAIR_RENDEZVOUS = {n for n in SCENARIOS if n.startswith("pair_")}


def run(name, tmp, settings, mp, mode, sabotage=None, switch=None,
        borrowed=False):
    """One run of one scenario: (events, durable files, recorder). `mode` is
    off / on / on-checked; `switch` is another raw value for the variable;
    `borrowed` runs it on a class that is not the executor (section 6)."""
    root = tmp / ("%s-%s" % (name, mode))
    root.mkdir()
    st = dict(settings)
    with mp.context() as m:
        m.setenv("L5_SHARED_RESERVATION", str(root / "l5_shared_reservation.json"))
        m.setenv("L5_LIVE_AUTH_LEDGER", str(root / "auth_ledger.jsonl"))
        if mode.startswith("on") or switch is not None:
            st[ENV] = "ON" if switch is None else switch
            m.setenv(ENV, st[ENV])
        else:
            m.delenv(ENV, raising=False)
            st.pop(ENV, None)
        #: the harness's package nonces are random; give every run the same
        nonce = iter(range(10 ** 6))
        m.setattr(PKG.secrets, "token_hex", lambda n=4: "%0*x" % (2 * n, next(nonce)))
        #: two legs sent at once reach the scripted venue in either order;
        #: send them one after the other so its order ids are repeatable
        if name not in PAIR_RENDEZVOUS:
            m.setattr(X, "simul_send", in_turn)
        #: research switches are refused at start (test 5 pins that). As in
        #: tests/l5_btc5m_research_session.py: start clean on the scripted
        #: venue, then run with them. Same for every mode.
        start = RUN.Session.start

        def scripted_start(session):
            with m.context() as scoped:
                for key in X.OPEN_EXPERIMENTS:
                    scoped.delenv(key, raising=False)
                return start(session)
        m.setattr(RUN.Session, "start", scripted_start)
        if sabotage is not None:
            sabotage(m)
        rec = Recorder(m, roots=(root, tmp), check=mode == "on-checked",
                       by_order=name in PAIR_RENDEZVOUS)
        if borrowed:
            rec.calls, rec.classes = {}, []
            m.setattr(X, "Btc5mExecutor", not_the_executor(rec.calls, rec.classes))
        out = SCENARIOS[name](root, st, m)
        rec.events.append(["result", plain(out, rec.roots)])
    return rec.events, files(root, name in PAIR_RENDEZVOUS), rec


def in_turn(sends):
    out = []
    for f in sends:
        try:
            out.append(f())
        except BaseException as exc:                           # noqa: BLE001
            out.append((None, exc))
    return out


def first_difference(a, b):
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return i, x, y
    return (min(len(a), len(b)), "<end>", "<end>") if len(a) != len(b) else None


# ------------------------------------------------- 1. equality, off vs on

@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_on_changes_no_decision_refusal_loss_check_or_ledger_byte(
        tmp_path, settings, monkeypatch, name):
    off, off_files, r_off = run(name, tmp_path, settings, monkeypatch, "off")
    on, on_files, r_on = run(name, tmp_path, settings, monkeypatch, "on")
    assert not r_off.memos                      # off: no memo object exists
    assert first_difference(off, on) is None
    assert on_files == off_files and off_files
    # the same again with every memoized read recomputed from the ledger
    chk, chk_files, r_chk = run(name, tmp_path, settings, monkeypatch, "on-checked")
    assert first_difference(off, chk) is None and chk_files == off_files
    if name != "restart_reload":                # (no step runs in that one)
        assert r_on.memos and not r_on.broken
        assert r_on.hits > 0 and r_chk.checked > 0


# ------------------------------------------ 2. every change is seen at once

class Rig:
    """A tracked executor with two order rows, used inside a real step scope."""

    def __init__(self, tmp, mp, on="ON"):
        if on is None:
            mp.delenv(ENV, raising=False)
        else:
            mp.setenv(ENV, on)
        self.ex, self.path = H.load(tmp, mp)
        self.hm = self.ex.__dict__.get("_hist_memo")

    def in_step(self, body):
        """`body(ex)` exactly as a step would run it: through the scope."""
        return X._hm_step_scope(lambda ex: body(ex))(self.ex)

    def fresh(self, body):
        """`body(ex)` with nothing memoized (outside any step)."""
        return body(self.ex)


def figures(ex):
    m = H.MARKET
    return plain([ex.live_orders(), ex._resting(m, NOW), ex._seq(m),
                  ex._cancel_pending(m), ex._order_class(m, "UP", D(".5")),
                  ex._order_class(m, "DOWN", D(".5")), ex.fees_paid(m),
                  ex._profit_lock_state(m), ex.pending_worst_case_usd(),
                  ex.pending_worst_case_usd(exclude=m), ex.day_settled_pnl(NOW),
                  ex.settled_history(), ex.inventory(m)])


def row(ex, coid, **kw):
    return X._hm_new(ex, X._HM_ROW, H.order(coid, **kw))


def _insert(ex):
    ex._ledger["orders"][X.COID_PREFIX + "new"] = row(
        ex, X.COID_PREFIX + "new", state=X.NEW, side="DOWN")


def _state(ex):
    ex._ledger["orders"][H.FIRST]["state"] = X.LIVE


def _uncertain(ex):
    ex._ledger["orders"][H.FIRST]["state"] = X.LIVE
    ex._uncertain(H.FIRST, "TEST")                 # the production path


def _fill(ex):                                     # as the fill booking writes it
    r = ex._ledger["orders"][H.FIRST]
    r["filled_qty"], r["filled_cost"] = "0.50", "0.26"
    leg = ex._ledger["inventory"].setdefault(
        r["market"], X._hm_new(ex, X._HM_LEGS, {})).setdefault(
            r["side"], X._hm_new(ex, X._HM_LEG, {"qty": "0", "cost": "0"}))
    leg["qty"], leg["cost"] = "0.50", "0.26"


def _fee(ex):
    _fill(ex)
    ex._ledger["orders"][H.FIRST].update(post_only=False, venue_fees="0.02")


def _cancel(ex):
    r = ex._ledger["orders"][H.FIRST]
    r["state"] = X.LIVE
    r["cancel_requested"] = True


def _remove(ex):
    del ex._ledger["orders"][H.SECOND]


def _settle(ex):
    _fill(ex)
    assert not ex.settle(H.MARKET, True)["provisional"]   # the production path


def _resettle(ex):
    _settle(ex)
    ex._ledger["settled"][H.MARKET]["settlement_pnl"] = "-0.26"


def _other_market(ex):
    other = dict(H.order(X.COID_PREFIX + "x", state=X.LIVE), market="cpc-other",
                 filled_qty="0.2", filled_cost="0.1")
    ex._ledger["orders"][X.COID_PREFIX + "x"] = X._hm_new(ex, X._HM_ROW, other)


CHANGES = {"insert": _insert, "state": _state, "uncertain": _uncertain,
           "fill": _fill, "fee": _fee, "cancel_requested": _cancel,
           "delete": _remove, "settlement": _settle, "resettlement": _resettle,
           "other_market_row": _other_market}


def reflects(tmp_path, monkeypatch, kind):
    rig = Rig(tmp_path, monkeypatch)
    assert rig.hm is not None and type(rig.ex._ledger["orders"]) is X._HistDict
    seen = {}

    def body(ex):
        seen["before"] = figures(ex)
        hits = rig.hm.hits
        assert figures(ex) == seen["before"] and rig.hm.hits > hits   # reused
        CHANGES[kind](ex)
        seen["after"] = figures(ex)                # the very next read
    rig.in_step(body)
    assert rig.hm.broken is None and rig.hm.depth == 0 and not rig.hm.cache
    assert seen["after"] == rig.fresh(figures)     # what the ledger now says
    assert seen["after"] != seen["before"]         # and the change is in it


@pytest.mark.parametrize("kind", sorted(CHANGES))
def test_the_read_after_each_kind_of_change_reflects_it(tmp_path, monkeypatch, kind):
    reflects(tmp_path, monkeypatch, kind)


def test_a_released_hold_and_its_pending_figure_follow_the_cancel(tmp_path, monkeypatch):
    """Reservation release: the hold of an order read terminal is dropped by
    the same step's sync, from the ledger as it now is."""
    rig = Rig(tmp_path, monkeypatch)
    seen = {}

    def body(ex):
        _other_market(ex)
        coid = X.COID_PREFIX + "x"
        assert X.RESV.reserve(lane=X.STRATEGY, key=coid, usd=D("0.26"),
                              now=NOW, cap_usd=D("5"))["ok"]
        seen["held"] = ex.pending_worst_case_usd()
        r = ex._ledger["orders"][coid]
        r["state"], r["filled_qty"], r["filled_cost"] = X.CANCELLED, "0", "0"
        seen["sync"] = ex.sync_reservation()
        seen["after"] = ex.pending_worst_case_usd()
    rig.in_step(body)
    assert seen["sync"]["ok"] and seen["sync"]["released"] == [X.COID_PREFIX + "x"]
    assert seen["held"] > seen["after"] == rig.fresh(lambda ex: ex.pending_worst_case_usd())


def test_every_mutating_method_is_counted_before_it_changes_anything(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    hm, r = rig.hm, rig.ex._ledger["orders"][H.FIRST]
    ops = [lambda: r.__setitem__("state", X.LIVE), lambda: r.update(state=X.NEW),
           lambda: r.update({"state": X.LIVE}), lambda: r.__ior__({"state": X.NEW}),
           lambda: r.setdefault("fresh_key", 1), lambda: r.pop("fresh_key"),
           lambda: r.__delitem__("slot"), lambda: r.pop("absent", None)]
    for op in ops:
        before = (hm.o, dict(r))
        op()
        assert hm.o > before[0]
    assert hm.broken is None
    assert r.setdefault("state", "ignored") == X.NEW   # present: no change
    whole = rig.ex._ledger["orders"]
    for op in (lambda: whole.__setitem__("k", row(rig.ex, "k")), lambda: whole.pop("k"),
               lambda: whole.update(k=row(rig.ex, "k")), lambda: whole.__delitem__("k")):
        before = (hm.o, hm.sel)
        op()
        assert hm.o > before[0] and hm.sel > before[1] and hm.broken is None
    for n, op in enumerate((lambda d: d.popitem(), lambda d: d.clear())):
        (tmp_path / str(n)).mkdir()
        other = Rig(tmp_path / str(n), monkeypatch)
        before = other.hm.sel
        op(other.ex._ledger["orders"][H.FIRST])    # a row emptied: never trusted again
        assert other.hm.sel > before and other.hm.broken == "ROW_FIELD_REMOVED"
    # every dict mutator there is, is overridden (a new one would bypass the count)
    mutators = {n for n in dir(dict) if n in (
        "__setitem__", "__delitem__", "__ior__", "clear", "pop", "popitem",
        "setdefault", "update")}
    assert mutators == {n for n in mutators if n in vars(X._HistDict)}
    assert {n for n in dir(dict) if not n.startswith("__")} - set(vars(X._HistDict)) == {
        "copy", "fromkeys", "get", "items", "keys", "values"}
    # copies are ordinary dicts: nothing outside the ledger is tracked
    assert type(dict(r)) is dict and type(r.copy()) is dict
    assert type(copy.copy(r)) is dict and type(copy.deepcopy(r)) is dict
    assert json.loads(json.dumps(rig.ex._ledger, sort_keys=True)) == json.loads(
        json.dumps(copy.deepcopy(rig.ex._ledger), sort_keys=True))


@pytest.mark.parametrize("how,why", [
    ("plain_row", "UNTRACKED_VALUE"), ("plain_leg", "UNTRACKED_VALUE"),
    ("plain_record", "UNTRACKED_VALUE"), ("nested_field", "FIELD_NOT_SCALAR"),
    ("state_removed", "ROW_FIELD_REMOVED"), ("row_cleared", "ROW_FIELD_REMOVED"),
    ("foreign_row", "UNTRACKED_VALUE")])
def test_anything_it_cannot_track_turns_it_off_for_good(tmp_path, monkeypatch, how, why):
    rig = Rig(tmp_path, monkeypatch)
    ex, led = rig.ex, rig.ex._ledger

    def body(ex):
        figures(ex)
        if how == "plain_row":                     # as an older caller or a test writes
            led["orders"]["p"] = H.order("p", state=X.LIVE)
        elif how == "plain_leg":
            led["inventory"].setdefault(H.MARKET, {})
        elif how == "plain_record":
            led["settled"]["m"] = dict(settled_at=NOW.isoformat(), settlement_pnl="1")
        elif how == "nested_field":
            led["orders"][H.FIRST]["venue_fees"] = {"value": "0.01"}
        elif how == "state_removed":
            led["orders"][H.FIRST].pop("state", None)
            led["orders"][H.FIRST]["state"] = X.LIVE
        elif how == "row_cleared":
            keep = dict(led["orders"][H.FIRST])
            led["orders"][H.FIRST].clear()
            led["orders"][H.FIRST].update(keep, state=X.LIVE)
        else:                                      # a row tracked by another executor
            other = Rig(tmp_path / "other", monkeypatch)
            led["orders"]["f"] = other.ex._ledger["orders"][H.FIRST]
        assert rig.hm.broken == why and X._hm_live(ex) is None
        hits = rig.hm.hits
        got = figures(ex)
        assert rig.hm.hits == hits                 # nothing served from it
        return got
    (tmp_path / "other").mkdir()
    assert rig.in_step(body) == rig.fresh(figures)
    assert rig.in_step(lambda ex: X._hm_live(ex)) is None   # and it stays off


def test_it_is_in_force_only_inside_a_step_on_the_adopted_ledger(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    ex, hm = rig.ex, rig.hm
    assert X._hm_live(ex) is None                   # between steps: nothing kept
    assert rig.in_step(lambda e: X._hm_live(e)) is hm
    assert rig.in_step(lambda e: rig.in_step(lambda e2: X._hm_live(e2))) is hm
    assert hm.depth == 0 and not hm.cache

    def raises(e):
        figures(e)
        raise RuntimeError("step failed")
    with pytest.raises(RuntimeError):
        rig.in_step(raises)
    assert hm.depth == 0 and not hm.cache          # a failed step leaves nothing
    held = ex._ledger["orders"]
    ex._ledger["orders"] = dict(held)              # a replaced map is not the adopted one
    assert rig.in_step(lambda e: X._hm_live(e)) is None
    ex._ledger["orders"] = held
    assert rig.in_step(lambda e: X._hm_live(e)) is hm
    ex._ledger_ok = False
    assert rig.in_step(lambda e: X._hm_live(e)) is None
    ex._ledger_ok = True
    monkeypatch.setattr(ex, "inventory", ex.inventory)     # a test double
    hits = hm.hits
    rig.in_step(lambda e: (e.pending_worst_case_usd(), e.pending_worst_case_usd()))
    assert hm.hits == hits                         # computed afresh both times

    class Other(EX):
        pass
    sub = Other(None, rig.path)
    assert "_hist_memo" not in sub.__dict__ and type(sub._ledger["orders"]) is dict


def test_a_ledger_it_cannot_track_whole_is_left_untouched(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    ex, path = H.load(tmp_path, monkeypatch)
    ex._ledger["orders"][H.FIRST]["venue_fees"] = {"value": "0.01"}
    ex._save()
    monkeypatch.setenv(ENV, "ON")
    again = EX(None, path)
    assert again._hist_memo is None and type(again._ledger["orders"]) is dict
    assert all(type(r) is dict for r in again._ledger["orders"].values())


# --------------------------------- 3. a missed invalidation would be caught

def _no_counting(mp):
    mp.setattr(X._HistMemo, "touch", lambda self, kind, key, value: None)


def _selection_not_counted(mp):
    real = X._HistMemo.touch

    def touch(self, kind, key, value):
        sel = self.sel
        real(self, kind, key, value)
        self.sel = sel
    mp.setattr(X._HistMemo, "touch", touch)


def _inventory_not_counted(mp):
    real = X._HistMemo.touch

    def touch(self, kind, key, value):
        o, i = self.o, self.i
        real(self, kind, key, value)
        self.o, self.i = o, i
    mp.setattr(X._HistMemo, "touch", touch)


def _settlement_not_counted(mp):
    real = X._HistMemo.touch

    def touch(self, kind, key, value):
        s_ = self.s
        real(self, kind, key, value)
        self.s = s_
    mp.setattr(X._HistMemo, "touch", touch)


def caught(name, tmp, settings, mp, mode, sabotage):
    """Does this suite notice the sabotaged memo in `name`? How, or None."""
    off, off_files, _ = run(name, tmp, settings, mp, "off")
    try:
        got, got_files, _ = run(name, tmp, settings, mp, mode, sabotage=sabotage)
    except Stale as exc:
        return "STALE_READ:%s" % str(exc).split("(")[0]
    except BaseException as exc:                               # noqa: BLE001
        return "SCENARIO_FAILED:%s" % type(exc).__name__
    if first_difference(off, got) is not None:
        return "EVENTS_DIFFER"
    return "LEDGER_DIFFERS" if got_files != off_files else None


@pytest.mark.parametrize("name", ["pair_withheld", "pair_sent_after_reprice",
                                  "live_window", "accumulation_reversals"])
@pytest.mark.parametrize("mode", ["on", "on-checked"])
def test_a_memo_that_misses_every_change_fails_the_equality_test(
        tmp_path, settings, monkeypatch, name, mode):
    assert caught(name, tmp_path, settings, monkeypatch, mode, _no_counting)
    # and the unsabotaged memo is NOT reported (the detector is not vacuous)
    (tmp_path / "x").mkdir()
    assert caught(name, tmp_path / "x", settings, monkeypatch, mode, None) is None


@pytest.mark.parametrize("name", ["pair_withheld", "live_window"])
def test_a_memo_that_misses_membership_and_state_changes_is_caught_in_a_session(
        tmp_path, settings, monkeypatch, name):
    assert caught(name, tmp_path, settings, monkeypatch, "on-checked",
                  _selection_not_counted)


#: NO SCRIPTED SESSION changes another market's rows or the settled map in the
#: middle of a step, so a session cannot show a missed count for the figures
#: that read only those (`pending_worst_case_usd`, the settled figures). The
#: per-change test above is what catches each of them:
@pytest.mark.parametrize("sabotage,kind", [
    (_no_counting, "insert"), (_no_counting, "fill"), (_no_counting, "settlement"),
    (_selection_not_counted, "insert"), (_selection_not_counted, "state"),
    (_selection_not_counted, "uncertain"), (_selection_not_counted, "delete"),
    (_selection_not_counted, "cancel_requested"),
    (_inventory_not_counted, "fill"), (_inventory_not_counted, "fee"),
    (_inventory_not_counted, "other_market_row"),
    (_settlement_not_counted, "settlement"), (_settlement_not_counted, "resettlement")])
def test_a_memo_that_misses_one_kind_of_change_fails_the_per_change_test(
        tmp_path, monkeypatch, sabotage, kind):
    sabotage(monkeypatch)
    with pytest.raises(AssertionError):
        reflects(tmp_path, monkeypatch, kind)


def test_a_stale_read_is_caught_at_the_read_itself(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    _no_counting(monkeypatch)
    rec = Recorder(monkeypatch, check=True)

    def body(ex):
        ex.live_orders()
        ex._ledger["orders"][H.FIRST]["state"] = X.LIVE    # not counted
        ex.live_orders()
    with pytest.raises(Stale, match="live_orders"):
        rig.in_step(body)
    assert rec.checked >= 1


# ------------------------------------------- 4. off: no memo is consulted

@pytest.mark.parametrize("value", [None, "", "OFF", "on", "ON ", " ON", "1", "TRUE"])
def test_anything_but_exact_on_builds_and_consults_nothing(
        tmp_path, settings, monkeypatch, value):
    def forbid(mp):
        def boom(*a, **k):
            raise AssertionError("the memo was touched with the switch off")
        for name in ("adopt", "wrap", "touch", "__init__"):
            mp.setattr(X._HistMemo, name, boom)
        mp.setattr(X._HistDict, "__setitem__", boom)
    base, base_files, _ = run("live_window", tmp_path, settings, monkeypatch, "off")
    (tmp_path / "v").mkdir()
    (tmp_path / "r").mkdir()
    got, got_files, rec = run("live_window", tmp_path / "v", settings, monkeypatch,
                              "off", sabotage=forbid, switch=value)
    if value is None:
        monkeypatch.delenv(ENV, raising=False)
    else:
        monkeypatch.setenv(ENV, value)
    assert first_difference(base, got) is None and got_files == base_files
    assert not rec.memos
    assert X.step_history_memo_on() is False
    rig = Rig(tmp_path / "r", monkeypatch, on=value)
    assert "_hist_memo" not in rig.ex.__dict__
    assert all(type(rig.ex._ledger[k]) is dict for k in ("orders", "inventory", "settled"))
    assert all(type(r) is dict for r in rig.ex._ledger["orders"].values())
    assert rig.in_step(lambda ex: X._hm_live(ex)) is None


def test_switched_off_after_load_nothing_is_read_from_the_memo(tmp_path, monkeypatch):
    rig = Rig(tmp_path, monkeypatch)
    want = rig.fresh(figures)

    class Poisoned(dict):
        def get(self, *a, **k):
            raise AssertionError("the memo was consulted with the switch off")
        __getitem__ = __setitem__ = clear = get
    monkeypatch.setenv(ENV, "OFF")
    rig.hm.cache = Poisoned()
    assert X._hm_live(rig.ex) is None
    assert X._hm_step_scope(lambda ex: figures(ex))(rig.ex) == want
    # a row written while off is a plain dict; the tracked map then refuses
    # the memo for good, so turning the switch back on cannot serve from it
    rig.ex._ledger["orders"]["late"] = X._hm_new(
        rig.ex, X._HM_ROW, H.order("late", state=X.LIVE))
    assert type(rig.ex._ledger["orders"]["late"]) is dict
    monkeypatch.setenv(ENV, "ON")
    rig.hm.cache = {}
    assert rig.hm.broken == "UNTRACKED_VALUE"
    assert rig.in_step(figures) == rig.fresh(figures)


# --------------------------------------------- 5. no live package carries it

def test_it_is_a_research_switch_no_live_package_or_arm_accepts(tmp_path, monkeypatch):
    assert ENV == "L5_BTC5M_STEP_HISTORY_MEMO" and ENV in X.OPEN_EXPERIMENTS
    assert X.blocked_open_experiments({ENV: "ON"}) == (ENV,)
    assert X.blocked_open_experiments({ENV: "on"}) == (ENV,)        # not a disable
    assert X.blocked_open_experiments({ENV: "OFF"}) == ()
    assert X.blocked_open_experiments({ENV: ""}) == ()
    for maker in (True, False):                    # package build, validate, arm set
        POLICY.test_reject_package_and_extra_settings(ENV, maker)
    POLICY.test_runtime_refuses_before_overlay(ENV)     # the runtime arm
    # readiness, preflight and the arming boundary of the production Session
    POLICY.test_readiness_and_preclaim_refuse(tmp_path, monkeypatch, ENV)


# ------------------- 6. a method borrowed by an object that is no executor
# The suite calls the executor's own functions on objects that are not
# executors: classes that borrow a few methods, a SimpleNamespace that carries
# only what one method reads. Such an object has none of this module's memo
# attributes and must never be asked for one: with the switch unset AND with
# it ON, every changed method gives it exactly what the parent commit gave.

M10, M05, M00 = (H.MARKET[:-5] + z for z in ("1910z", "1905z", "1900z"))
CA, CB, CC, CE = (X.COID_PREFIX + c for c in "abce")


def small_order(coid, state, side, **kw):
    return dict(dict(client_order_id=coid, market=M10, state=state, side=side,
                     slot=8, post_only=True, filled_qty="0", filled_cost="0",
                     price="0.52", qty="0.50", venue_order_id="v-" + coid[-1]), **kw)


def small_ledger(resting=True):
    """Plain dicts: a maker fill, a resting (or cancelled) bid, a taker fill
    with a venue fee, another market's row, and one settled window."""
    return {"version": 1, "halted_reason": None, "halt_kind": None, "orders": {
        CA: small_order(CA, X.FILLED, "UP", filled_qty="0.50", filled_cost="0.26"),
        CB: small_order(CB, X.LIVE if resting else X.CANCELLED, "DOWN", price="0.44"),
        CC: small_order(CC, X.FILLED, "DOWN", post_only=False, filled_qty="0.30",
                        filled_cost="0.135", price="0.45", qty="0.30",
                        venue_fees="0.01"),
        CE: small_order(CE, X.CANCELLED, "UP", market=M05, filled_qty="0.20",
                        filled_cost="0.08")},
        "inventory": {M10: {"UP": {"qty": "0.50", "cost": "0.26"},
                            "DOWN": {"qty": "0.30", "cost": "0.135"}},
                      M05: {"UP": {"qty": "0.20", "cost": "0.08"}}},
        "settled": {M00: {"settled_at": "2026-12-23T19:05:10+00:00",
                          "settlement_pnl": "0.0312", "residual_qty": "0",
                          "cost_basis": "0.48", "fees_in_cost": True,
                          "attribution": {"ok": True, "fees_usd": "0.004"}}}}


#: changed method -> (arguments, every attribute the PARENT's method reads off
#: the object, and what it returned for `small_ledger()`; both measured on the
#: parent commit 196c0bdfb. None: compared with the real class only)
BORROWED = {
    "live_orders": ((), ("_ledger",), {
        CB: small_order(CB, X.LIVE, "DOWN", price="0.44")}),
    "day_settled_pnl": ((NOW,), ("_ledger", "_ledger_ok"), "Decimal:0.0312"),
    "settled_history": ((), ("_ledger", "_ledger_ok"), {M00: {
        "at": "datetime:2026-12-23 19:05:10+00:00", "pnl": "Decimal:0.0312",
        "residual_qty": "Decimal:0", "cost_basis": "0.48", "provisional": None,
        "fees_in_cost": True, "venue_fees_usd": "Decimal:0.004",
        "unresolved_orders": None}}),
    "_order_class": ((M10, "UP", D(".5")), ("_ledger", "inventory"), ["OPEN", False]),
    "fees_paid": ((M10,), ("_ledger",), {"UP": "Decimal:0", "DOWN": "Decimal:0.01"}),
    "inventory": ((M10,), ("_ledger",), {
        "UP": {"qty": "Decimal:0.50", "cost": "Decimal:0.26"},
        "DOWN": {"qty": "Decimal:0.30", "cost": "Decimal:0.135"}}),
    "_resting": ((M10, NOW), ("_ledger",), [{
        "id": CB, "side": "DOWN", "price": "Decimal:0.44", "qty": "Decimal:0.50",
        "reason": None, "cancel_pending": False}]),
    "_seq": ((M10,), ("_ledger",), 2),
    "_cancel_pending": ((M10,), ("_ledger",), []),
    "pending_worst_case_usd": ((), ("_ledger", "_ledger_ok", "inventory",
                                    "pending_settlement"), "Decimal:0.3950"),
    "_profit_lock_state": ((M10,), ("_ledger", "_ledger_ok", "_profit_abc",
                                    "halted_reason"), None),
    "settle": ((M10, True), ("_ledger", "_ledger_ok", "inventory", "_accum_split",
                             "settlement_arithmetic"), None),
}


def bare(names, ledger, real, **given):
    """Only `names`, on an object that is not an executor: functions borrowed
    off the class as the suite's stand-ins borrow them, data given plainly.
    Any other name a method asks it for raises AttributeError."""
    obj = types.SimpleNamespace(**given)
    for n in (n for n in names if n not in given):
        v = vars(EX).get(n)
        if n == "_ledger":
            v = ledger
        elif isinstance(v, staticmethod):
            v = v.__func__
        elif callable(v):
            v = types.MethodType(v, obj)
        else:
            v = copy.deepcopy(getattr(real, n))
        setattr(obj, n, v)
    return obj


def no_clock(v):
    return [{k: x for k, x in r.items() if k != "age_s"} for r in v] \
        if isinstance(v, list) and v and isinstance(v[0], dict) else v


def borrowed_results(tmp_path, mp, switch, resting=True):
    """name -> (the bare object's result, the real class's with the switch
    unset, the object afterwards)."""
    out = {}
    mp.delenv(ENV, raising=False)
    real = EX(None, tmp_path / ("real-%s-%s.json" % (switch, resting)))
    assert "_hist_memo" not in vars(real)
    for name, (args, needs, _) in BORROWED.items():
        mp.delenv(ENV, raising=False)
        real._ledger = small_ledger(resting)
        want = no_clock(plain(getattr(EX, name)(real, *args)))
        if switch is not None:
            mp.setenv(ENV, switch)
        obj = bare(needs, small_ledger(resting), real)
        got = no_clock(plain(getattr(EX, name)(obj, *args)))
        assert sorted(vars(obj)) == sorted(needs)              # it grew nothing
        led = obj._ledger                                      # and holds plain dicts
        assert all(type(v) is dict for v in (
            led, led["orders"], led["inventory"], led["settled"],
            *led["orders"].values(), *led["settled"].values()))
        out[name] = (got, want, obj)
    return out


@pytest.mark.parametrize("switch", [None, "ON"])
def test_a_borrowed_method_asks_the_object_for_nothing_new(
        tmp_path, monkeypatch, switch):
    assert not [n for n in vars(EX) if n.startswith(("_hm_", "_hist_memo"))]
    seen = borrowed_results(tmp_path, monkeypatch, switch)
    for name, (_, _, parent) in BORROWED.items():
        got, want, _ = seen[name]
        assert got == want, name                   # the real class, switch unset
        if parent is not None:
            assert got == plain(parent), name      # the parent commit's value
    lock = seen["_profit_lock_state"][0]
    assert lock["ok"] is True
    assert lock["qty"] == {"UP": "Decimal:0.50", "DOWN": "Decimal:0.30"}
    assert lock["cost"] == {"UP": "Decimal:0.26", "DOWN": "Decimal:0.145"}
    assert lock["pending"] == [
        ["DOWN", "Decimal:0.50", "Decimal:0.44", "Decimal:0.00"]]
    # settlement with the bid still resting: figures only, nothing recorded
    got, _, obj = seen["settle"]
    assert got["provisional"] is True and got["settlement_pnl"] == "Decimal:0.105"
    assert got["matched_qty"] == "Decimal:0.30" and got["residual_side"] == "UP"
    assert got["attribution"]["matched"]["pair_cost"] == "0.97"
    assert M10 not in obj._ledger["settled"]
    # ... and with nothing open: the record it writes, a plain dict as before
    saved = []
    obj = bare(BORROWED["settle"][1], small_ledger(resting=False), None,
               _ledger_ok=True, _now=lambda: NOW,
               _save_or_halt=lambda: saved.append(1) or True)
    got = plain(EX.settle(obj, M10, True))
    rec = obj._ledger["settled"][M10]
    assert got["provisional"] is False and got["settled_at"] == NOW.isoformat()
    assert type(rec) is dict and saved == [1]
    assert (rec["settlement_pnl"], rec["settled_at"], rec["up_won"]) == (
        "0.105", NOW.isoformat(), True)
    assert plain(EX.settle(obj, M10, True))["already_settled"] is True


def test_a_borrowed_method_reads_a_tracked_ledger_as_any_other(tmp_path, monkeypatch):
    """ON, inside a step, an object that is not the executor is handed the
    tracked ledger itself: it scans it as it always did; the memo is not its."""
    rig = Rig(tmp_path, monkeypatch)
    assert rig.hm is not None
    rig.ex._ledger["orders"][H.FIRST]["state"] = X.LIVE
    calls = {"live_orders": (), "_seq": (H.MARKET,), "_cancel_pending": (H.MARKET,),
             "fees_paid": (H.MARKET,), "_resting": (H.MARKET, NOW),
             "inventory": (H.MARKET,)}

    def body(ex):
        hits, misses = rig.hm.hits, rig.hm.misses
        got = {n: no_clock(plain(getattr(EX, n)(bare(("_ledger",), ex._ledger, ex), *a)))
               for n, a in calls.items()}
        assert (rig.hm.hits, rig.hm.misses) == (hits, misses)   # never consulted
        return got, {n: no_clock(plain(getattr(ex, n)(*a))) for n, a in calls.items()}
    got, want = rig.in_step(body)
    assert got == want and got["live_orders"] and rig.hm.broken is None


#: the changed methods a bare object cannot reach alone: the step, the set
#: step, the pre-send re-decision, the order path and the fill booking
SITES = ("step", "_winwin_step", "_open_redecide", "_place", "_read", "settle")


def not_the_executor(calls, classes):
    """What the lane gets when it builds its executor: an instance of an
    unrelated class that borrows every function the executor defines. It is
    not a Btc5mExecutor and not a subclass of one."""
    def counted(name, fn):
        def call(self, *a, **k):
            calls[name] = calls.get(name, 0) + 1
            return fn(self, *a, **k)
        call.__name__ = name
        return call

    class Build(EX):
        def __new__(cls, *a, **k):
            ns = {n: v for n, v in vars(EX).items()
                  if n not in ("__dict__", "__weakref__")
                  and not n.startswith(("_hm_", "_hist_memo"))}
            for name in SITES:
                ns[name] = counted(name, ns[name])
            classes.append(type("Borrowed", (), ns))
            return classes[-1](*a, **k)
    return Build


@pytest.mark.parametrize("name,reached", [
    ("pair_reprice_before_claim", {"step", "_winwin_step", "_open_redecide", "_place"}),
    ("ladder_partial_raced_cancel", {"step", "_winwin_step", "_place", "_read", "settle"}),
    ("live_window", {"step", "_winwin_step", "_place", "_read", "settle"}),
])
def test_a_session_on_a_class_that_only_borrows_the_methods(
        tmp_path, settings, monkeypatch, name, reached):
    real, real_files, _ = run(name, tmp_path, settings, monkeypatch, "off")
    runs = {}
    for mode in ("off", "on"):
        d = tmp_path / ("borrowed-" + mode)
        d.mkdir()
        events, durable, rec = run(name, d, settings, monkeypatch, mode, borrowed=True)
        assert rec.exes and not rec.memos          # ON: nothing adopted, nothing kept
        for ex in rec.exes:
            assert type(ex).__name__ == "Borrowed" and not isinstance(ex, EX)
            assert not [n for n in dir(ex) if n.startswith(("_hm_", "_hist_memo"))]
            assert type(ex._ledger["orders"]) is dict
        assert set(rec.calls) == reached and all(rec.calls.values())
        assert durable == real_files and durable   # every ledger byte, as the real class
        runs[mode] = events
    assert first_difference(runs["off"], runs["on"]) is None
    assert [e for e in runs["on"] if e[0] == "result"] == \
        [e for e in real if e[0] == "result"]
