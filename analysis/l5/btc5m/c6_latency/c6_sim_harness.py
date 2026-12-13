"""MODELLED: C4 windows through the real runner/executor against the fix2
simulated venue. Simulated fills (book touches/trades through a resting bid).
Not venue evidence."""
import json, os
from decimal import Decimal as D
import pytest
from src import l5_btc5m_c6_timing as LAT
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_winwin_live_fix2 as F

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIGS = {
    "C5_BASELINE": {},
    "C6_EVENT_SAMECYCLE": {LAT.EVENT_LOOP_ENV: "ON", LAT.SAME_CYCLE_ENV: "ON"},
    "C6_FULL": {LAT.EVENT_LOOP_ENV: "ON", LAT.SAME_CYCLE_ENV: "ON",
                LAT.REPRICE_MIN_TICKS_ENV: "2"},
}
WINDOWS = {"1355": "0", "1400": "0"}   # both settled DOWN


def load(w):
    rows = json.load(open(os.path.join(HERE, "path_%s.json" % w)))
    rows = [{"t": r["t"], "bid": D(r["bid"]), "ask": D(r["ask"])} for r in rows]
    ts = [r["t"] for r in rows]
    import bisect
    def path(t):
        i = max(0, bisect.bisect_right(ts, t) - 1)
        r = rows[i]
        return {"bid": r["bid"], "ask": r["ask"], "age_s": 0.1}
    return rows, path


def crossed(rows, side, px, t_from):
    for r in rows:
        if r["t"] < t_from:
            continue
        a = r["ask"] if side == "UP" else 1 - r["bid"]
        b = r["bid"] if side == "UP" else 1 - r["ask"]
        if a <= px or b < px:
            return r["t"]
    return None


@pytest.mark.parametrize("w", sorted(WINDOWS))
@pytest.mark.parametrize("cfg", sorted(CONFIGS))
def test_sim(w, cfg, tmp_path, monkeypatch):
    for k in (LAT.MEASURE_ENV, LAT.EVENT_LOOP_ENV, LAT.SAME_CYCLE_ENV,
              LAT.REPRICE_MIN_TICKS_ENV):
        monkeypatch.delenv(k, raising=False)
    rows, path = load(w)
    env = {"L5_BTC5M_WINWIN_SEED_PARAMS": json.dumps(
        {"phased": 2, "two_sided_open": True}),
        "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "1.20", LAT.MEASURE_ENV: "ON"}
    env.update(CONFIGS[cfg])
    sim = F.Sim(tmp_path, monkeypatch, path, settle_px=WINDOWS[w],
                extra_env=env)
    monkeypatch.setattr(LAT, "wall", sim.clock)
    t0 = F.T0.timestamp()
    rep = sim.session.run()
    steps = sim.steps()
    # placement times and fill detection
    placed_t, fill_det = {}, {}
    lat = {"cancel_confirm_to_replace_submit_s": [], "decision_to_ack_s": [],
           "same_cycle_replace": 0}
    for s in steps:
        for p in s.get("placed") or ():
            placed_t[p[3]] = s["t_in_window_s"]
        for f in s.get("fills") or ():
            fill_det.setdefault(f[3], s["t_in_window_s"])
        L = s.get("latency") or {}
        for k in ("cancel_confirm_to_replace_submit_s", "decision_to_ack_s"):
            lat[k] += L.get(k) or []
        lat["same_cycle_replace"] += L.get("same_cycle_replace") or 0
    f2d = []
    for oid, td in fill_det.items():
        i = sim.venue.by_oid.get(oid)
        if not i or oid not in placed_t:
            continue
        tc = crossed(rows, i["side"], D(str(i["price"])), placed_t[oid])
        if tc is not None:
            f2d.append(round(td - tc, 2))
    # cancel -> next same-side submit (step times)
    ww = [s for s in sim.venue.sent if s.get("reason") == WW.REASON]
    inv = sim.ex.inventory(F.M0)
    out = {"label": "MODELLED_SIM_FILLS", "window": w, "config": cfg,
           "steps": len(steps), "submits": len(ww),
           "cancels": len(sim.venue.cancelled),
           "fills": {k: [str(v["qty"]), str(v["cost"])] for k, v in inv.items()},
           "fill_to_decision_s_modelled": sorted(f2d),
           "cancel_confirm_to_replace_submit_s": lat["cancel_confirm_to_replace_submit_s"],
           "same_cycle_replace": lat["same_cycle_replace"],
           "settlement_pnl_sim": str((rep.get("settlement") or {}).get("settlement_pnl")),
           "orders": [(round(placed_t.get(o, -1), 1), i["side"], str(i["price"]), str(i["qty"]))
                      for o, i in sim.venue.by_oid.items()]}
    with open(os.path.join(HERE, "sim_out", "out_%s_%s.json" % (w, cfg)), "w") as fh:
        json.dump(out, fh, indent=1)
