"""Randomised search (#259) for the reserve caveat: an order admitted under an earlier, lower high water that
breaches the CURRENT ratchet after a later fill. Production path, 15:00 switch set + wake switches, random UP
bid paths with random scripted maker fills. Deterministic seeds. Simulated venue: mechanism evidence only."""
from __future__ import annotations
import json, os, random
import pytest
from tests import test_l5_btc5m_integrated_accumulation as A
from tests import test_l5_btc5m_integrated_prod as IP
from tests.test_l5_btc5m_first_fill_trace import F_WAKE
from tests.test_l5_btc5m_reserve_invariant import check
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

N = int(os.environ.get("L5_SWEEP_N", "24"))
EXTRA = {k: "ON" for k in ("L5_BTC5M_WW_PROFIT_INTERVAL", "L5_BTC5M_WW_PROFIT_INTERVAL_EXTEND")} \
    if os.environ.get("L5_SWEEP_EXTEND") == "1" else {}


def path(seed):
    rnd = random.Random(seed)
    p, rows, t = 0.50, [], 0.0
    while t < 240:
        rows.append((round(t, 1), "%.2f" % p, "%.2f" % (p + 0.01)))
        t += rnd.choice([3, 5, 8, 12])
        p = min(0.95, max(0.04, p + rnd.choice([-1, 1]) * rnd.choice([0.02, 0.05, 0.10, 0.15])))
    fills = sorted((round(rnd.uniform(2, 230), 1), rnd.choice(["UP", "DOWN"])) for _ in range(rnd.randint(3, 9)))
    return rows, fills


@pytest.mark.parametrize("seed", range(N))
def test_reserve_sweep(tmp_path, monkeypatch, seed):
    rows, fills = path(seed)
    sim = IP.prod_run(tmp_path, monkeypatch, rows, dict(A.INTEGRATED, **F_WAKE, **EXTRA), fill_at=fills,
                      setup=lambda s: A.recorder(s))
    v = check(sim)
    from decimal import Decimal as D
    from src import l5_btc5m_winwin_seed as W
    from tests.test_l5_btc5m_reserve_invariant import _fills
    fl, hw0, rises = _fills(sim), None, 0
    for r in sim.trace:                        # a ratchet rise observed with orders already resting
        hw = W.high_water([(s_, q_, c_) for t_, s_, q_, c_ in fl if t_ <= r["t"]])
        if hw is not None and hw > 0 and (hw0 is None or hw > hw0) and r["pend"]:
            rises += 1
        hw0 = hw if hw is not None else hw0
    #: REALISED breaches: a fill after which the filled floor is below 0.5 x the high water reached before it
    q_, c_, hwb, real = {"UP": D(0), "DOWN": D(0)}, {"UP": D(0), "DOWN": D(0)}, None, []
    for t_, s_, dq, dc in fl:
        q_[s_] += dq
        c_[s_] += dc
        f_ = W.floor(q_, c_)
        if hwb is not None and hwb > 0 and f_ < D("0.5") * hwb:
            real.append((t_, s_, str(dq), str(dc), str(hwb), str(f_)))
        hwb = f_ if hwb is None or f_ > hwb else hwb
    st = os.environ.get("L5_SWEEP_STATS")
    if st:
        with open(st, "a") as fh:
            fh.write(json.dumps({"seed": seed, "fills": len(fl), "rises_with_resting": rises, "realised": real}) + "\n")
    out = os.environ.get("L5_TRACE_OUT")
    if out and v:
        json.dump({"seed": seed, "viol": v, "events": A.fill_events(sim)}, open(os.path.join(out, "sweep_%d.json" % seed), "w"))
    assert not v, v[:2]
