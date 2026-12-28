"""INDEPENDENT ACCUMULATION V1: the reviewed defects, one test each (offline, no venue).

Every test here fails on the owner-supplied patch as applied (8dba63362 + the carried safety fixes) and
passes on the corrected code. Fills in the fuzz tests are SCRIPTED: a resting bid fills only when the
scripted market trades at or through its price. Nothing here is a trading result.
"""
import contextlib
import io
import json
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_inventory_first as IF
from src import l5_btc5m_runner as R
from src import l5_btc5m_winwin_seed as WW
from src import pmus_ws_evidence_recorder as REC
from tests import test_l5_btc5m_package_inventory_first as P
from tests.test_l5_btc5m_independent import PARAMS, PROFILE, args, book
from tests.test_l5_btc5m_inventory_first import propose

UP, DOWN = "UP", "DOWN"
Q = D(".01")


def package(extra=()):
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc = P.P.main(list(args()) + list(extra))
    finally:
        P.P.set_stage(None)
    doc = json.loads(buf.getvalue())
    assert rc == 0 and doc["validation"]["ok"], doc["validation"]
    return doc


def legacy_package():
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc = P.P.main(list(P.MODE))
    finally:
        P.P.set_stage(None)
    doc = json.loads(buf.getvalue())
    assert rc == 0 and doc["validation"]["ok"], doc["validation"]
    return doc


# ------------------------------------------------------------------ the resting order (churn)

@pytest.mark.parametrize("mid", [".45", ".46", ".47"])
def test_resting_opening_is_kept_on_a_one_tick_move_of_the_bid(mid):
    """Sent at 0.43 on a 0.44 bid. The bid moves a tick: the order is still one the policy admits and is
    returned as it is (the executor keeps it). The patch marked it REASSESS: cancel and re-send."""
    o, tr = propose([], book(mid), 20, cfg=PROFILE, resting=(UP, D(".10"), D(".43")))
    assert tr["resting"] is None and tr.get("kept") == "RESTING_KEPT", tr
    assert (o["side"], o["qty"], o["price"], o["post_only"]) == (UP, D(".10"), D(".43"), True)


def test_resting_order_above_the_best_bid_is_not_kept():
    o, tr = propose([], book(".40"), 20, cfg=PROFILE, resting=(UP, D(".10"), D(".43")))
    assert tr["resting"] == "ABOVE_QUOTE" and (o["price"], o["side"]) == (D(".38"), UP)


def test_resting_order_the_market_left_is_requoted_once_then_kept():
    far = dict(cfg=PROFILE, resting=(UP, D(".10"), D(".30")))
    o, tr = propose([], book(".45"), 20, **far)                       # no send count: band only
    assert tr["resting"] == "REQUOTE_BAND" and o["price"] == D(".43")
    o, tr = propose([], book(".45"), 20, risk_sends_left=3, **far)
    assert tr["resting"] == "REQUOTE_BAND"
    o, tr = propose([], book(".45"), 20, risk_sends_left=2, **far)    # the sends left are kept
    assert tr["resting"] is None and o["price"] == D(".30") and tr["kept"] == "RESTING_KEPT"


def test_resting_cover_is_kept_and_handed_to_the_existing_reprice_rules():
    held = [(UP, D(".10"), D(".043"))]
    # the cover rests at 0.50; the bid moved a tick: a fresh cover at 0.51 is still admitted -> the proposal
    # is the fresh one with `resting` None (the executor's stable-quote / band rules decide a re-price)
    o, tr = propose(held, book(".47"), 30, cfg=PROFILE, resting=(DOWN, D(".10"), D(".50")))
    assert tr["resting"] is None and o["side"] == DOWN and o["kind"] == IF.IMPROVE
    # the market ran away (no cover inside the ceiling now) and no add is admitted: it stays where it is
    o, tr = propose(held, book(".42"), 30, cfg=PROFILE, resting=(DOWN, D(".10"), D(".50")))
    assert tr["resting"] is None and tr["kept"] == "RESTING_COMPLEMENT_KEPT"
    assert (o["side"], o["price"], o["qty"]) == (DOWN, D(".50"), D(".10"))
    # an add IS admitted (5c under the last fill): it takes the one slot, as in the patch
    o, tr = propose(held, book(".39"), 30, cfg=PROFILE, resting=(DOWN, D(".10"), D(".50")))
    assert tr["resting"] == "SLOT_FOR_ADD" and (o["side"], o["kind"]) == (UP, IF.ACCUMULATE)
    # ... unless the executor would hold that add back (last risk-adding send before 240 s)
    o, tr = propose(held, book(".39"), 30, cfg=PROFILE, resting=(DOWN, D(".10"), D(".50")),
                    risk_sends_left=1)
    assert tr["kept"] == "RESTING_COMPLEMENT_KEPT" and tr["skipped"][UP] == "LAST_RISK_SEND_HELD"


def test_resting_order_that_breaks_a_rule_now_is_given_up():
    # 0.10 resting into the final minute: above the late clip
    _, tr = propose([], book(".45"), 240, cfg=PROFILE, resting=(UP, D(".10"), D(".43")))
    assert tr["resting"] == "PHASE_SIZE"
    # risk-adding order from 260 s
    _, tr = propose([], book(".45"), 260, cfg=PROFILE, resting=(UP, D(".05"), D(".43")))
    assert tr["resting"] == "LATE"
    # a cover priced above the ceiling against what is held
    _, tr = propose([(UP, D(".10"), D(".06"))], book(".55"), 30, cfg=PROFILE,
                    resting=(DOWN, D(".10"), D(".45")))
    assert tr["resting"] == "ABOVE_CEILING"


def test_partly_filled_order_keeps_its_remainder():
    """START 0.10 @ 0.43 fills 0.03. The patch judged the 0.07 remainder as a NEW add against its own fill
    (LADDER_STEP) and cancelled it whatever else was possible. The remainder is the same rung: it is given
    up only for a buy of the light side (the behaviour tests/test_l5_btc5m_independent.py pins)."""
    fills = [(UP, D(".03"), D(".0129"))]
    kw = dict(cfg=PROFILE, resting=(UP, D(".07"), D(".43")), resting_filled=(D(".03"), D(".0129")))
    # no cover is admissible (a 0.01 commission on 0.03 contracts is 33c a share): the remainder stays
    paid = [(UP, D(".03"), D(".0229"))]
    o, tr = propose(paid, book(".45"), 10, fee_per_order=D(".01"),
                    **dict(kw, resting_filled=(D(".03"), D(".0229"))))
    assert tr["resting"] is None and tr.get("kept") == "RESTING_KEPT", tr
    assert (o["side"], o["qty"], o["price"]) == (UP, D(".07"), D(".43"))
    # a cover of the 0.03 held is admissible: it takes the one slot
    o, tr = propose(fills, book(".45"), 10, **kw)
    assert (o["side"], o["kind"], o["qty"]) == (DOWN, IF.IMPROVE, D(".03")) and tr["resting"] is None
    # a fill row that is not the resting order's own is refused, never guessed
    _, tr = propose(fills, book(".45"), 10, cfg=PROFILE, resting=(UP, D(".07"), D(".43")),
                    resting_filled=(D(".02"), D(".0086")))
    assert tr["resting"] == "OWN_FILL_UNMATCHED"
    # the remainder of a SECOND rung is judged against the fill BEFORE its own
    two = [(UP, D(".10"), D(".043")), (UP, D(".04"), D(".0152"))]
    _, tr = propose(two, book(".40"), 40, cfg=PROFILE, resting=(UP, D(".06"), D(".38")),
                    resting_filled=(D(".04"), D(".0152")))
    assert tr["resting"] is None
    _, tr = propose(two, book(".42"), 40, cfg=PROFILE, resting=(UP, D(".06"), D(".40")),
                    resting_filled=(D(".04"), D(".0152")))
    assert tr["resting"] in ("LADDER_STEP", "NOT_DISCOUNTED")


# ---------------------------------------------------------------------- price rules

@pytest.mark.parametrize("mid,side", [(".98", UP), (".02", DOWN)])
def test_no_opening_on_the_dear_side_when_the_cheap_side_cannot_be_quoted(mid, side):
    """Book 0.97/0.99: the patch skipped the unquotable cheap side and opened the favourite at 0.96."""
    o, tr = propose([], book(mid), 5, cfg=PROFILE)
    assert o is None and tr["skipped"][side] == "START_BAND", tr


def test_opening_is_on_the_side_that_is_not_dearer():
    for mid in (".30", ".45", ".55", ".80"):
        o, _ = propose([], book(mid), 5, cfg=PROFILE)
        assert o["kind"] == IF.START and o["price"] <= D(".48")
        assert o["side"] == (UP if D(mid) <= D(".5") else DOWN)


def test_dust_fill_with_a_flat_commission_does_not_lift_the_ladder():
    """UP 0.01 filled at 0.43 with a 0.01 commission: all-in 1.43 a share. The patch compared the next add
    with 1.43 and admitted UP at 0.58. The reference is the price paid."""
    fills = [(UP, D(".01"), D(".0143"))]
    for mid in (".60", ".45", ".42"):
        o, tr = propose(fills, book(mid), 30, cfg=PROFILE, fee_per_order=D(".01"))
        assert o is None or o["side"] != UP, (mid, o, tr)
    o, tr = propose(fills, book(".40"), 30, cfg=PROFILE, fee_per_order=D(".01"))
    assert o is None or o["side"] != UP or o["price"] <= D(".38")


def test_late_opening_is_the_late_clip_under_a_strict_open():
    """240-259 s with OPEN_QTY_STRICT: the patch required exactly 0.10 while the phase allows 0.05, so no
    opening was possible in the final minute."""
    o, tr = propose([], book(".45"), 240, cfg=PROFILE, strict_open=True)
    assert o and (o["kind"], o["qty"]) == (IF.START, D(".05")), tr
    o, _ = propose([], book(".45"), 239, cfg=PROFILE, strict_open=True)
    assert o["qty"] == D(".10")
    assert propose([], book(".45"), 260, cfg=PROFILE, strict_open=True)[0] is None


def test_nothing_that_adds_risk_is_proposed_once_the_sends_are_spent():
    o, tr = propose([], book(".45"), 50, cfg=PROFILE, risk_sends_left=0)
    assert o is None and set(tr["skipped"].values()) == {"WINDOW_ORDER_CAP_SPENT"}
    held = [(UP, D(".10"), D(".043"))]
    o, tr = propose(held, book(".62"), 50, cfg=PROFILE, risk_sends_left=0)
    assert o["kind"] == IF.IMPROVE                               # a cover is never held by the count
    o, tr = propose(held, book(".30"), 50, cfg=PROFILE, risk_sends_left=1)
    assert o is None and tr["skipped"][UP] == "LAST_RISK_SEND_HELD"
    o, tr = propose(held, book(".30"), 245, cfg=PROFILE, risk_sends_left=1)
    assert (o["kind"], o["qty"]) == (IF.ACCUMULATE, D(".05"))


def test_the_reason_reported_is_the_one_at_the_largest_size():
    """Every size is refused: 0.10 down to 0.03 by the reserved floor, 0.02 and 0.01 because a 0.02
    commission is a dollar a share. The patch reported the LAST reason (PRICE), hiding the one that mattered."""
    fills = [(UP, D(".10"), D(".079"))]
    o, tr = propose(fills, book(".40"), 60, cfg=PROFILE, fee_per_order=D(".02"))
    assert o is None and tr["skipped"][UP] == "RESERVED_FLOOR", tr


# ---------------------------------------------------------------------- maker-only and the downside

def test_maker_only_fuzz():
    rnd = random.Random(7)
    n = 0
    for _ in range(4000):
        mid = D(rnd.randint(3, 97)) / 100
        fills = []
        if rnd.random() < .6:
            s = rnd.choice([UP, DOWN])
            px = D(rnd.randint(5, 60)) / 100
            fills.append((s, D(".10"), D(".10") * px))
        rest = None
        if rnd.random() < .4:
            rest = (rnd.choice([UP, DOWN]), D(rnd.randint(1, 10)) / 100, D(rnd.randint(2, 90)) / 100)
        o, tr = propose(fills, book(mid), rnd.choice([5, 100, 239, 245, 259, 265]), cfg=PROFILE,
                        resting=rest, risk_sends_left=rnd.choice([None, 0, 1, 2, 4]))
        if o is None:
            continue
        n += 1
        bid = (mid - Q) if o["side"] == UP else (D(1) - mid - Q)
        ask = (mid + Q) if o["side"] == UP else (D(1) - mid + Q)
        assert o["post_only"] is True and Q <= o["price"] < ask
        if tr.get("kept"):
            assert rest == (o["side"], o["qty"], o["price"]) and o["price"] <= bid
        else:
            assert o["price"] == bid - Q
    assert n > 500


@pytest.mark.parametrize("regime", ["one_way", "walk", "reversals"])
@pytest.mark.parametrize("fee", ["0", ".01"])
@pytest.mark.parametrize("partial", [False, True])
def test_modeled_downside_holds_after_every_fill(regime, fee, partial):
    """SCRIPTED. The planner with a resting order, fills only when the scripted bid trades through the
    order's price (whole, or 0.01-0.04 at a time), one commission an order at most the amount reserved.
    After EVERY fill both settlement payoffs are >= -0.10, imbalance <= 0.20 shares, and once a positive
    floor was held at least half of the best one is kept."""
    fee = D(fee)
    seen = {"fills": 0, "two_sided": 0, "kept": 0, "partial": 0}
    for seed in range(60):
        rnd = random.Random(1000 + seed)
        mid, fills, rest, own, peak = D(".50"), [], None, None, D(0)
        charged = False
        for step in range(54):
            t = step * 5
            if regime == "one_way":
                mid = max(D(".04"), mid - D(rnd.choice([0, 1, 1, 2])) / 100)
            elif regime == "walk":
                mid = min(D(".96"), max(D(".04"), mid + D(rnd.randint(-3, 3)) / 100))
            else:
                mid = D(".50") + D(str(round(.15 * __import__("math").sin(t / (8 + seed % 17)), 2)))
            bk = book(mid)
            if rest is not None:
                side_bid = (mid - Q) if rest[0] == UP else (D(1) - mid - Q)
                if side_bid < rest[2]:                                   # traded through
                    got = min(rest[1], D(rnd.randint(1, 4)) / 100) if partial else rest[1]
                    c = got * rest[2] + (ZERO if charged else fee)
                    charged = True
                    if own is not None:
                        i = max(j for j, f in enumerate(fills) if f[0] == rest[0])
                        assert fills[i] == (rest[0],) + own
                        fills[i] = (rest[0], own[0] + got, own[1] + c)
                    else:
                        fills.append((rest[0], got, c))
                    i = max(j for j, f in enumerate(fills) if f[0] == rest[0])
                    own = fills[i][1:]
                    rest = (rest[0], rest[1] - got, rest[2]) if rest[1] > got else None
                    if rest is None:
                        own = None
                    qty = {s: sum((f[1] for f in fills if f[0] == s), ZERO) for s in WW.SIDES}
                    total = sum((f[2] for f in fills), ZERO)
                    floor = min(qty.values()) - total
                    assert floor >= D("-.10"), (seed, t, fills)
                    assert abs(qty[UP] - qty[DOWN]) <= D(".20")
                    assert peak <= 0 or floor >= peak / 2, (seed, t, floor, peak)
                    peak = max(peak, floor)
                    seen["fills"] += 1
                    seen["partial"] += rest is not None
                    seen["two_sided"] += min(qty.values()) > 0
            o, tr = propose(fills, bk, t, cfg=PROFILE, fee_per_order=fee if fills else ZERO,
                            resting=rest, resting_filled=own if rest is not None else None,
                            observed_peak=max(peak, ZERO))
            if rest is not None and (o is None or tr.get("resting") is not None
                                     or (o["side"], o["price"]) != (rest[0], rest[2])):
                rest, own = None, None                                    # withdrawn (cancel confirmed)
                continue                                                  # the new order goes next step
            seen["kept"] += rest is not None
            if rest is None and o is not None:
                rest, own, charged = (o["side"], o["qty"], o["price"]), None, False
    # the property is not vacuous: fills happened, some orders were kept resting across steps
    assert seen["fills"] >= 60 and seen["kept"] >= 60, seen
    assert not partial or seen["partial"] >= 20, seen
    assert regime == "one_way" or fee or seen["two_sided"] >= 5, seen


ZERO = D(0)


# ---------------------------------------------------------------------- book integrity

def _independent_env(mp, on=True):
    mp.setenv(IF.ENV, "ON")
    mp.setenv(WW.PARAMS_ENV, json.dumps(PARAMS if on else {"phased": 2, "swing": .05}))
    mp.delenv(X.POSITION_CYCLE_ENV, raising=False)


LIVE = {"connected": True, "gap_suspected": False, "btc5m_full_age_s": 0.2, "slug_frame_age_s": 0.2}


@pytest.mark.parametrize("bad,why", [
    ({"gap_suspected": True}, "AUTH_BOOK_GAP_SUSPECTED"),
    ({"connected": False}, "AUTH_BOOK_DISCONNECTED"),
    ({"btc5m_full_age_s": 30.0}, "AUTH_BOOK_MARKET_STALE"),
    ({"btc5m_full_age_s": None}, "AUTH_BOOK_MARKET_STALE")])
def test_market_book_integrity_applies_to_the_mode(monkeypatch, bad, why):
    """A socket kept fresh by heartbeats while THIS market's book is stale, gapped or disconnected: the
    carried 663114052 rules were gated on the position cycle alone and did not apply to this mode."""
    _independent_env(monkeypatch)
    assert X.independent_v1_on() and X.market_book_integrity_on()
    assert X.cycle_book_liveness_fault(dict(LIVE)) is None
    assert X.cycle_book_liveness_fault(dict(LIVE, **bad)) == why
    # the snapshot's liveness evidence reaches the decision
    depth = R.depth_from_snapshot(dict(LIVE, **bad, bid="0.49", ask="0.51", stream_age_s="0.05"))
    assert all(k in depth for k in ("connected", "gap_suspected", "btc5m_full_age_s"))
    assert REC._btc5m_integrity_on() is True                            # noqa: SLF001


def test_market_book_integrity_is_unchanged_without_the_mode(monkeypatch):
    _independent_env(monkeypatch, on=False)                             # legacy inventory-first
    assert not X.independent_v1_on() and not X.market_book_integrity_on()
    assert X.cycle_book_liveness_fault(dict(LIVE, gap_suspected=True)) is None
    assert "connected" not in R.depth_from_snapshot(dict(LIVE, bid="0.49", ask="0.51"))
    assert REC._btc5m_integrity_on() is False                           # noqa: SLF001
    monkeypatch.delenv(IF.ENV)
    assert not X.market_book_integrity_on() and REC._btc5m_integrity_on() is False   # noqa: SLF001


def test_recorder_orders_frames_by_time_for_the_mode(monkeypatch):
    _independent_env(monkeypatch)
    assert REC._btc5m_older("2030-01-01T12:00:10.500Z", "2030-01-01T12:00:10Z",       # noqa: SLF001
                            REC._btc5m_integrity_on()) is False                        # noqa: SLF001


# ---------------------------------------------------------------------- commission not stated

def test_no_new_risk_while_a_fill_has_no_stated_commission():
    """REBASELINED (commission evidence fix): this test used to accept ANY `venue_fees` value on the row as
    the commission of its fill -- a value stated before the fill, or at a smaller filled quantity, released
    the hold. The commission now has to be stated WITH the fill: for a working order by a read that
    reported the row's current filled quantity, for an ended order by the read that found it ended (or a
    later read of it). Every refusal the old test asserted is kept; what it accepted is narrowed."""
    rows = {"a": {"market": "m", "post_only": True, "filled_qty": "0.10", "venue_fees": None, "state": "LIVE"},
            "b": {"market": "other", "post_only": True, "filled_qty": "0.10"}}
    assert X.independent_new_risk_hold(rows, "m") == X.FEE_UNSTATED
    rows["a"]["venue_fees"] = "0"
    # (was: no hold) a value with no record of the filled quantity it was stated at is not evidence
    assert X.independent_new_risk_hold(rows, "m") == X.FEE_UNSTATED
    rows["a"][X.FEE_AT_QTY_KEY] = "0.04"                     # stated at a smaller fill: still not evidence
    assert X.independent_new_risk_hold(rows, "m") == X.FEE_UNSTATED
    rows["a"][X.FEE_AT_QTY_KEY] = "0.10"                     # stated by a read at the current fill
    assert X.independent_new_risk_hold(rows, "m") is None
    rows["a"]["state"] = "CANCELLED"                         # ended: the working-order value is not enough
    assert X.independent_new_risk_hold(rows, "m") == X.FEE_UNSTATED
    rows["a"]["venue_fees_terminal"] = "0"
    assert X.independent_new_risk_hold(rows, "m") is None
    rows["a"]["venue_fees"] = "-1"
    rows["a"]["venue_fees_terminal"] = "-1"
    assert X.independent_new_risk_hold(rows, "m") == X.FEE_UNSTATED
    assert X.independent_new_risk_hold({"c": {"market": "m", "post_only": True, "filled_qty": "0"}}, "m") is None
    # the row of the OTHER market is not this function's: it is `independent_earlier_fee_hold`'s, which
    # holds for it (no settlement record: a loss stop may still count that market)
    rows["a"].update(venue_fees="0", venue_fees_terminal="0")
    assert X.independent_new_risk_hold(rows, "m") is None
    assert X.independent_earlier_fee_hold(rows, "m", {}, None, None) == X.FEE_UNSTATED_EARLIER


# ---------------------------------------------------------------------- the grant pins the mode

def test_the_package_pins_the_mode_in_both_grant_documents():
    arm = package()["arm_set"]
    for key in X.FIRST_CHECK_DOCS:
        assert json.loads(arm[key])[X.INDEPENDENT_FIELD] == X.INDEPENDENT_BOUNDS
    assert X.inventory_first_fault(arm, arming=True) is None
    assert X.INDEPENDENT_BOUNDS["total_sends_per_window"] == 10
    assert X.INDEPENDENT_BOUNDS["risk_sends_per_window"] == X.INVENTORY_FIRST_MAX_WINDOW_ORDERS == 4


def _seed(arm, **over):
    doc = json.loads(arm[WW.PARAMS_ENV])
    for k, v in over.items():
        if v is None:
            doc.pop(k, None)
        else:
            doc[k] = v
    return dict(arm, **{WW.PARAMS_ENV: json.dumps(doc)})


@pytest.mark.parametrize("over,key", [
    (dict(max_imbalance_shares=.5), "max_imbalance_shares"), (dict(seed_downside_usd=.4), "modeled_downside_usd"),
    (dict(last_add_s=295), "last_new_risk_s"), (dict(late_from_s=250), "last_new_risk_s"),
    (dict(complete_until_s=295, late_from_s=260), "stop_s"), (dict(swing=0.1), "swing"),
    (dict(retain_frac=.75), "retain_frac"), (dict(max_imbalance_shares=.1), "max_imbalance_shares")])
def test_parameters_other_than_the_pinned_ones_are_refused_at_arming(over, key):
    """The same approved documents accepted any of these: the planner only clamped them."""
    arm = _seed(package()["arm_set"], **over)
    assert X.inventory_first_fault(arm, arming=True) == (
        X.INVENTORY_FIRST_INVALID + ":INDEPENDENT_PARAMS_NOT_PINNED:" + key)


def test_an_approval_of_this_mode_runs_no_other_decider():
    arm = _seed(package()["arm_set"], independent_v1=None)              # legacy inventory-first under it
    assert X.inventory_first_fault(arm, arming=True) == (
        X.INVENTORY_FIRST_INVALID + ":INDEPENDENT_GRANT_WITHOUT_MODE")


@pytest.mark.parametrize("key", X.FIRST_CHECK_DOCS)
def test_a_document_that_does_not_state_the_mode_is_refused(key):
    arm = package()["arm_set"]
    doc = json.loads(arm[key])
    doc.pop(X.INDEPENDENT_FIELD)
    assert X.inventory_first_fault(dict(arm, **{key: json.dumps(doc)}), arming=True) == (
        X.INVENTORY_FIRST_INVALID + ":INDEPENDENT_GRANT_NOT_PINNED:" + key)
    doc[X.INDEPENDENT_FIELD] = dict(X.INDEPENDENT_BOUNDS, late_clip_from_s=240.0)     # a number of another type
    assert X.inventory_first_fault(dict(arm, **{key: json.dumps(doc)}), arming=True) is not None
    doc[X.INDEPENDENT_FIELD] = dict(X.INDEPENDENT_BOUNDS, max_imbalance_shares="0.40")
    assert X.inventory_first_fault(dict(arm, **{key: json.dumps(doc)}), arming=True) is not None


def test_the_legacy_inventory_first_package_is_untouched_by_the_pin():
    doc = legacy_package()
    arm = doc["arm_set"]
    assert X.inventory_first_fault(arm, arming=True) is None
    assert all(X.INDEPENDENT_FIELD not in json.loads(arm[k]) for k in X.FIRST_CHECK_DOCS)
    assert "independent_accumulation" not in doc
    assert set(doc["closeout_set"]) == {"L5_BTC5M_LIVE", "PMUS_Q1_ARM", "L5_SHADOW_ONLY", "L5_SUBMIT_PAUSE"}
    assert any("reference opening B" in l for l in doc["approval_summary"])
    # and a legacy set that merely adds the flag is not this package
    bad = P.P.inventory_first_failures(_seed(arm, independent_v1=True))
    assert any(x[1] in (X.INDEPENDENT_FIELD, X.INVENTORY_FIRST_ENV) for x in bad), bad


# ---------------------------------------------------------------------- approval text and retirement

def test_the_approval_summary_describes_this_strategy():
    text = "\n".join(package()["approval_summary"])
    assert "INDEPENDENT ACCUMULATION V1" in text and "no opening pair and no taker" in text
    for must in ("0.20 contracts one-sided", "0.10 USD", "whole campaign 0.30 USD", "0.05 from 240 s",
                 "from 260 s", "from 270 s", "at most 10 of any kind", "fewer than 4 orders",
                 "exposure", "1.00 USD", "0.40 USD", "0.50 USD", "NOT APPROVED, NOT ARMED",
                 "SCRIPTED SIMULATION"):
        assert must in text, must
    for wrong in ("reference opening B", "dearer leg", "contracts per side", "must be >="):
        assert wrong not in text, wrong


def test_the_closeout_set_is_the_static_disarm():
    """Retirement of what the package set is ownership-checked and whole-or-nothing: see
    tests/test_l5_btc5m_independent_review2.py (the close-out set itself only disarms)."""
    doc = package()
    out = doc["closeout_set"]
    assert out == {"L5_BTC5M_LIVE": "", "PMUS_Q1_ARM": "", "L5_SHADOW_ONLY": "1", "L5_SUBMIT_PAUSE": "1"}
    import hashlib
    assert doc["ownership"]["keys"][WW.PARAMS_ENV] == hashlib.sha256(
        doc["arm_set"][WW.PARAMS_ENV].encode()).hexdigest()


def test_the_hard_limit_table_is_the_small_stage_table_unchanged():
    doc = package()
    st = doc["stage"]
    assert (st["exposure_usd"], st["side_usd"], st["unmatched_usd"], st["window_loss_usd"],
            st["campaign_loss_usd"], st["contracts"], st["windows"]) == (
        "1.00", "1.00", "0.40", "0.50", "0.50", "0.10", "3")
    assert not any("allowance" in k for k in st)
    arm = doc["arm_set"]
    assert arm[X.WINDOW_ORDER_CAP_ENV] == "4" and json.loads(arm["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is False
    assert all("TAKER" not in k or str(v).strip() in ("", "NO", "OFF") for k, v in arm.items())
