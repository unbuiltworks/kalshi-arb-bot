"""LOCK-AND-GROW candidate 3e261e46e, end to end through the REAL executor (run from a checkout
of that commit; this file is NOT part of the candidate).

Originally: R2 lock preserve, end to end through the REAL executor.

The production straddle configuration with the $0.02 trajectory dip and
`L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE=YES` is driven over randomised
windows. The venue fills our orders in full, in part, in a race with
their cancel, and the process restarts mid-window from its ledger.

THE INVARIANT (the controller's own promise, and O6's definition): at a
step whose inventory guarantee w = min(UP wins, DOWN wins) is > 0, every
order the step LEAVES WORKING (resting and not cancel-requested, its own
new places included) was certified jointly at every fill state. So until
the next step, the inventory plus ANY fills of those orders keeps the
guarantee >= w. Fills of orders whose cancel was already requested (the
cancel race) are not certified and are counted separately as leakage.
"""
import json
import random
from decimal import Decimal as D

import pytest

from src import l5_behaviour_probe as P
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_execution import (ARMED, MARKET, T0, W_1200,
                                           W_1205, armed, authorize_5m,
                                           clean_env)  # noqa: F401
from tests.test_l5_btc5m_continuous_participation import Rig6
from tests.test_l5_btc5m_probe_completion_e2e import (PRODUCTION, RATES,
                                                       campaign, halt)

EPS = D("0.000000001")
RECOVERY = {"L5_BTC5M_STRADDLE_RECOVERY_MODE": "MAKER",
            "L5_BTC5M_RECOVERY_PAIR_CAP_EXEMPT": "YES"}


def _g(inv):
    """(UP wins, DOWN wins) P&L of {side: {qty, cost}}."""
    c = inv[C.UP]["cost"] + inv[C.DOWN]["cost"]
    return inv[C.UP]["qty"] - c, inv[C.DOWN]["qty"] - c


def _sub(a, b):
    return {s: {"qty": a[s]["qty"] - b[s]["qty"],
                "cost": a[s]["cost"] - b[s]["cost"]} for s in C.SIDES}


def _add(a, b):
    return {s: {"qty": a[s]["qty"] + b[s]["qty"],
                "cost": a[s]["cost"] + b[s]["cost"]} for s in C.SIDES}


def _inv(rig):
    rig.ex.poll()
    return rig.ex.inventory(MARKET)


def _working(rig):
    """venue oid -> ledger row, for orders the executor leaves working:
    open in its ledger and NOT cancel-requested."""
    by_vid = {}
    for r in rig.ex._ledger["orders"].values():
        if (r.get("market") == MARKET and r["state"] in X.OPEN
                and not r.get("cancel_requested")
                and r.get("venue_order_id")):
            by_vid[r["venue_order_id"]] = r
    return by_vid


def _setup(monkeypatch, preserve, recovery, dip="0.02", min_usd=None):
    if min_usd is None:
        monkeypatch.delenv("L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_MIN_USD", raising=False)
    else:
        monkeypatch.setenv("L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_MIN_USD", min_usd)
    for k in RATES + (P.DOC_ENV,):
        monkeypatch.delenv(k, raising=False)
    for k in RECOVERY:
        monkeypatch.delenv(k, raising=False)
    for k, v in PRODUCTION.items():
        monkeypatch.setenv(k, v)
    if dip:
        monkeypatch.setenv(X.STRADDLE_TRAJECTORY_DIP_ENV, dip)
    if preserve:
        monkeypatch.setenv(X.STRADDLE_TRAJECTORY_LOCK_PRESERVE_ENV, "YES")
    else:
        monkeypatch.delenv(X.STRADDLE_TRAJECTORY_LOCK_PRESERVE_ENV,
                           raising=False)
    if recovery:
        for k, v in RECOVERY.items():
            monkeypatch.setenv(k, v)
    monkeypatch.setenv(P.LOSS_HALT_ENV, json.dumps(halt()))
    monkeypatch.setenv(P.CAMPAIGN_DOC_ENV, json.dumps(
        campaign(completion=P.COMPLETION_PAYOFF_AWARE)))


def _fresh_auth(monkeypatch, path):
    """A fresh owner authorization per window, so one window's submission
    count never starves the next (each window is an independent sample)."""
    path.mkdir(parents=True, exist_ok=True)
    authorize_5m(monkeypatch, path, now_fn=lambda: T0,
                 starts=(W_1200, W_1205))
    for k, v in ARMED.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("L5_SHARED_RESERVATION",
                       str(path / "shared_reservation.json"))


def run_window(tmp_path, seed, monkeypatch, *, restart_p=0.05, race_p=0.25):
    """One randomised window. Returns the per-step audit rows."""
    _fresh_auth(monkeypatch, tmp_path)
    rig = Rig6(tmp_path, max_live_orders=X.live_order_bound(),
               ev_waiver_fn=P.evaluate)
    rnd = random.Random(seed)
    p, t, audit = 0.50, 2.0, []
    while t < 290:
        p = min(0.95, max(0.05, p + rnd.choice([-0.06, -0.03, 0, 0.03, 0.06])))
        b = "%.2f" % p
        a = "%.2f" % (p + rnd.choice([0.01, 0.01, 0.02]))
        #: THE CANCEL RACE: some working orders fill if the step cancels
        #: them (the venue fills instead of cancelling)
        rig.venue.fill_on_cancel = {o for o in rig.working()
                                    if rnd.random() < race_p}
        inv_k = _inv(rig)
        w_k = min(_g(inv_k))
        bk = dict(rig.book(bid=b, ask=a), bid_shares="40", ask_shares="40")
        rep = rig.ex.step(market=MARKET, book=bk, t_in_window_s=t,
                          p_up="0.50", p_source="TEST")
        lock = {}
        n_sent = len(rig.venue.sent)
        #: fills that happened DURING the step: the cancel races
        inv_race = _inv(rig)
        cert = _working(rig)
        rig.venue.fill_on_cancel = set()
        for oid in list(rig.working()):
            if oid not in cert:
                continue
            u = rnd.random()
            if u < 0.3:
                rig.venue.fill(oid)
            elif u < 0.45:
                q = D(str(rig.venue.by_oid[oid]["qty"]))
                h = (q * D(str(rnd.choice([0.25, 0.5, 0.75])))
                     ).quantize(D("0.01"))
                cum = D(rig.venue.cum[oid])
                if h > cum:
                    rig.venue.fill(oid, qty=h)
        rig.tick(5)
        inv_all = _inv(rig)
        certified = _sub(inv_all, inv_race)
        g_cert = min(_g(_add(inv_k, certified)))
        g_all = min(_g(inv_all))
        new = rig.venue.sent[n_sent:]
        audit.append({"new_reasons": [s.get("reason") for s in new],
                      "lg": rep.get("lock_grow"), "t": t, "w_k": w_k, "g_cert": g_cert, "g_all": g_all,
                      "lock": lock, "race": _sub(inv_race, inv_k),
                      "why": rep.get("why"),
                      "reasons": [s.get("reason") for s in rig.venue.sent]})
        if rnd.random() < restart_p:
            rig.restart()
        t += 5
    return audit



M = D("0.01")
DIP = D("0.02")


def _floor(w, arm_b):
    """The floor the controller certifies at a locked step (w > 0)."""
    if arm_b and w >= M:
        return w
    return w - DIP


@pytest.mark.parametrize("arm_b", [True, False])
@pytest.mark.parametrize("recovery", [True, False])
def test_lock_and_grow_certified_fills_never_breach_the_arm_floor(
        tmp_path, monkeypatch, armed, arm_b, recovery):
    _setup(monkeypatch, preserve=arm_b, recovery=recovery, min_usd="0.01")
    c = {"locked": 0, "at_M": 0, "breach": 0, "rec_locked": 0, "rec_sent": 0,
         "win_M": 0, "win_M_end_ge_M": 0, "windows": 0}
    for seed in range(40):
        au = run_window(tmp_path / ("s%d" % seed), seed, monkeypatch)
        c["windows"] += 1
        hit = False
        for a in au:
            c["rec_sent"] += sum(1 for r in a["new_reasons"]
                                 if r and "RECOVERY" in str(r))
            if a["w_k"] > 0:
                c["locked"] += 1
                c["at_M"] += a["w_k"] >= M
                hit = hit or a["w_k"] >= M
                if a["g_cert"] < _floor(a["w_k"], arm_b) - EPS:
                    c["breach"] += 1
                #: recovery never places while the position is locked
                c["rec_locked"] += sum(1 for r in a["new_reasons"]
                                       if r and "RECOVERY" in str(r))
                if arm_b:
                    assert a["lg"]["on"] is True and a["lg"]["min_usd"] == "0.01"
        if hit:
            c["win_M"] += 1
            c["win_M_end_ge_M"] += au[-1]["g_all"] >= M - EPS
    print("LOCKGROW arm_b=%s recovery=%s %s" % (arm_b, recovery, c))
    assert c["breach"] == 0, c
    assert c["rec_locked"] == 0, c
    assert c["locked"] >= 500, c
    if arm_b:
        #: once at M, the guarantee is kept to the end (no leakage here)
        assert c["win_M_end_ge_M"] == c["win_M"], c
