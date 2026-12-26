"""The zero-wait proposal is separately bound to its offline authorizing documents."""
import json
from decimal import Decimal as D
import pytest
from tests.test_l5_btc5m_cycle_admission import ARGS, _package, lane_env, A, X, proposed

FIRST = list(ARGS)
FIRST[FIRST.index("--ww-open-taker-wait-s") + 1] = "0"


def first_check_env():
    lane = lane_env(_package(FIRST)["arm_set"])
    assert X.position_cycle_fault(lane, arming=True) is None
    return lane


def test_wait_change_requires_new_documents():
    lane = first_check_env()
    assert lane[X.WW_OPEN_TAKER_WAIT_ENV] == "0"
    assert X.ww_open_taker_cfg(lane)["fallback_retries"] == 0
    # REWRITTEN: the 30-second variant no longer exists; only the immediate
    # IOC is accepted, with its own documents.
    for arming in (True, False):
        assert str(X.position_cycle_fault(dict(lane, **{X.WW_OPEN_TAKER_WAIT_ENV: "30"}),
                                          arming=arming)).startswith(X.POSITION_CYCLE_INVALID + ":")
    for v in ("", "00", " 0", "0 ", "1", "30"):
        assert X.position_cycle_fault(dict(lane, **{X.WW_OPEN_TAKER_WAIT_ENV: v}))
    for key in X.FIRST_CHECK_DOCS:
        d = json.loads(lane[key])
        assert d.pop(X.FIRST_CHECK_FIELD) == X.FIRST_CHECK_POLICY
        changed = dict(lane, **{key: json.dumps(d)})
        assert X.position_cycle_fault(changed)
        changed[X.WW_OPEN_TAKER_WAIT_ENV] = "30"
        assert X.position_cycle_fault(changed)
    for key in (X.POSITION_CYCLE_ENV, X.WW_OPEN_TAKER_ENV, X.RESV_GROSS_LOSS_SPLIT_ENV):
        changed = dict(lane)
        changed.pop(key)
        assert X.position_cycle_fault(changed, arming=True)
        assert X.position_cycle_fault(dict(lane, **{key: "OFF"}))


@pytest.mark.parametrize("overrides", [
    {"L5_BTC5M_OPEN_TAKER_MAX_LOSS_PER_CONTRACT": value}
    for value in ("0", "OFF", "NO")
] + [
    {"L5_BTC5M_INV_RECOVERY": "ON"},
    {"L5_BTC5M_PARTIAL_RECOVERY": "OFF"},
    # At a .48 maker with .01 paid and a .60 offer this combination
    # priced .37 as .0396, omitting the paid fee from the .047 loss.
    {"L5_BTC5M_INV_RECOVERY": "ON", "L5_BTC5M_PARTIAL_RECOVERY": "OFF"},
])
def test_first_check_refuses_inherited_recovery_overrides(overrides):
    lane = dict(first_check_env(), **overrides)
    for arming in (True, False):
        assert X.position_cycle_fault(lane, arming=arming) == (
            X.POSITION_CYCLE_INVALID + ":FIRST_CHECK_RECOVERY_PLAN")


def test_first_check_admission():
    out = A.simulate_admission(first_check_env(), conservative_headroom="1.00")
    assert out["ok"] and not out["reservation_refusals"], out["failures"]
    assert out["capabilities"] == {c: "PASS" for c in A.CAPS}
    for run in out["runs"].values():
        assert run["preflight"] == "PASSED" and run["reconcile"]["qty_match"]
        iocs = [o for o in run["orders"] if not o["post_only"]]
        assert len(iocs) <= 1
        for o in iocs:
            assert o["t"] <= 120 and o["reason"] == X.TAKER_OPEN_COMPLETE_REASON
            assert D(o["inv_before"][o["side"]]) == 0
            assert D(o["qty"]) <= max(map(D, o["inv_before"].values()))


# Synthetic mirror books with full depth at both observed prices. The
# new ask is one cent cheaper than the initial missing-side ask.
CASES = [
    ("UP", ".48", (".49",".51"), (".50",".52"), ".50", ".02", "-.010"),
    ("DOWN", ".48", (".49",".51"), (".48",".50"), ".50", ".02", "-.010"),
]


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("executed", [True, False])
def test_reprice_after_confirmed_withdrawal(tmp_path, case, executed):
    from tests.test_l5_btc5m_winwin_live_fix2 import T0
    h, paid, before, after, limit, fee, floor = case
    mid = D(".50")
    state = {"withdrawn": False, "cross": [], "filled": False, "steps": []}

    def snapshot():
        return (after if state["withdrawn"] else before) + ("100", "100", ".1")

    def path(t):
        if t < 5:
            return dict(bid=mid-D(".01"), ask=mid+D(".01"), age_s=.1, fee_coefficient=D(".11"))
        b, a, bs, az, age = snapshot()
        # The venue states its fee coefficient: a crossing is refused without it.
        return dict(bid=D(b), ask=D(a), bid_shares=D(bs), ask_shares=D(az), age_s=float(age),
                    fee_coefficient=D(".11"))

    def prepare(sim):
        v = sim.venue
        cancel, read, depth, step = v.cancel, v.order, v.ws_book.snapshot, sim.ex.step

        def book(m):
            t = sim.clock() - T0.timestamp()
            if t >= 5 and not state["filled"]:
                v.fill(state["oid"])
                state["filled"] = True
            return path(t)

        def ws(m):
            r = depth(m)
            if sim.clock() - T0.timestamp() >= 5:
                _, _, bs, az, age = snapshot()
                r.update(bid_shares=bs, ask_shares=az, stream_age_s=age)
            return r

        def revoke(oid, market_slug=None):
            state["withdrawn"] = True
            return cancel(oid, market_slug)

        def order(oid):
            row = read(oid)
            if not v.by_oid[oid]["post_only"] and D(row["cumQuantity"]):
                row["commissionNotionalTotalCollected"] = {"value": fee}
            return row

        def trace(**kw):
            r = step(**kw)
            if kw["t_in_window_s"] <= 10:
                fb = (r.get("maker_hybrid") or {}).get("fallback") or {}
                state["steps"].append((kw["t_in_window_s"], fb.get("outcome"),
                                       (r.get("winwin") or {}).get("why"),
                                       (r.get("opening_cancel_fill") or {}).get("outcome")))
            return r

        sim.session.book_fn = book
        v.cancel, v.order, v.ws_book.snapshot, sim.ex.step = revoke, order, ws, trace

    def arrive(sim, oid, intent):
        v = sim.venue
        if intent["post_only"]:
            if intent["side"] == h and "oid" not in state:
                assert D(intent["price"]) == D(paid) and D(intent["qty"]) == D(".50")
                state["oid"] = oid
            return
        assert state["withdrawn"] and state["filled"]
        assert not any(k != oid and k not in v.retired and k not in v.full for k in v.by_oid)
        assert intent["side"] != h and D(intent["qty"]) == D(".50")
        state["cross"].append((sim.clock() - T0.timestamp(), D(intent["price"])))
        if executed:
            v.fill(oid)
        else:
            v.retired.add(oid)

    def inspect(sim, r):
        assert not sim.ex.live_orders()

    run = A.run_scenario(first_check_env(), "first_check_reprice", path, workdir=str(tmp_path),
                         conservative=D(1), venue=D(10), prepare=prepare,
                         post_submit=arrive, inspect=inspect)
    assert not run.get("error") and run["preflight"] == "PASSED", run.get("error")
    assert state["cross"] == [(5, D(limit))], state["steps"]
    assert run["reconcile"]["qty_match"] and run["recovery_check"]["ok"] is executed
    rec = run["reconcile"]
    assert D(rec["fees_usd"]) == (D(fee) if executed else 0)
    scores = [D(rec["payoff_if_" + k + "_usd"]) for k in ("up", "down")]
    if executed:
        assert scores == [D(floor)] * 2
    else:
        assert min(scores) == -D(paid) * D(".50")
