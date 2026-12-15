"""OPENING RELIABILITY replay (OFFLINE; SIMULATED/REPLAY; not venue evidence; no live parity shown).

The same full-controller replay as analysis/l5/btc5m/winwin_inventory/replay_ww.py arm B_OPENING_ONLY (production
runner + controller + executor + maker-hybrid step with the opening state machine and its taker recovery, on the e2e
harness; recorded public book + trade tape; THROUGH / QUEUE fill models), plus a per-step trace of the opening
state, the recovery's verdict and its priced plan, for the autopsy of one-legged openings.

Fill models: THROUGH / QUEUE (as replay_ww.py: a leg is live only once first seen at the NEXT ~5 s step) and
THROUGH_L1 / QUEUE_L1 (the same rules with a 1 s placement latency, every second evaluated).

  L5_OR_OUT=<dir> L5_OR_SHARD=i/N [L5_OR_ONLY=cfg,cfg] [L5_OR_MODELS=THROUGH,QUEUE,THROUGH_L1,QUEUE_L1] python -m pytest -q -p tests.conftest -p no:cacheprovider \\
      analysis/l5/btc5m/open_reliability/replay_open.py --basetemp=<private>
"""
from __future__ import annotations

import json
import os
import sys
from decimal import Decimal as D

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "open_admission_v2"))
import replay_recorded as RR  # noqa: E402
from src import l5_btc5m_cycle_profit_guard as CG  # noqa: E402
from src import l5_btc5m_maker_hybrid as MH  # noqa: E402
from tests import l5_btc5m_e2e_acceptance_harness as E  # noqa: E402

OUT = os.environ.get("L5_OR_OUT", "/tmp/claude-0/s/528723647497/scratchpad/openrel/replay")
BASE_ENV = {MH.OPEN_STATES_ENV: "ON", CG.GUARD_ENV: "ON", CG.MODE_ENV: "BOTH", CG.RETAIN_ENV: "0"}
LIVE_ENV = {MH.OPEN_STATES_ENV: "ON", CG.GUARD_ENV: "ON", CG.MODE_ENV: "LATE", CG.LATE_ENV: "150"}
HP = json.loads(E.MH_PARAMS)


def _p(**kw):
    return json.dumps(dict(HP, **kw))


#: cfg -> (env, MH params JSON or None = harness params)
CONFIGS = {
    "P0_BASE": (BASE_ENV, None),
    "P1_DEADLINE240": (BASE_ENV, _p(fallback_deadline_s=240)),
    "P2_RETRIES3": (BASE_ENV, _p(fallback_retries=3)),
    "P3_RUNG02": (BASE_ENV, _p(rung_margins=["0.02", "0.06", "0.12"])),
    "P4_DL240_RUNG02": (BASE_ENV, _p(fallback_deadline_s=240, rung_margins=["0.02", "0.06", "0.12"])),
    "P5_TICKS1": (BASE_ENV, _p(open_ticks_below=1)),
    "A0_C103": (LIVE_ENV, None),
}
#: CORE ACQUISITION addendum (PREREG.md): opening-only "O" and the C104 accumulation setting "W05", by recovery cap
from src import l5_btc5m_ww_inventory as WWI  # noqa: E402
for _cap in ("0.98", "1.02", "1.06", "1.12"):
    CONFIGS["O|%s" % _cap] = (dict(BASE_ENV, **{MH.OPEN_RECOVERY_CAP_ENV: _cap}), None)
    CONFIGS["W05|%s" % _cap] = (dict(LIVE_ENV, **{MH.OPEN_RECOVERY_CAP_ENV: _cap, WWI.ENV: "ON",
                                                   WWI.PARAMS_ENV: json.dumps({"risk_budget_usd": "0.05"})}), None)
for _cap in ("0.98", "1.12"):
    CONFIGS["WD|%s" % _cap] = (dict(LIVE_ENV, **{MH.OPEN_RECOVERY_CAP_ENV: _cap, WWI.ENV: "ON"}), None)
    #: the largest budget / clip / add count the planner's parameter bounds admit (_DECS / _INTS)
    CONFIGS["WMAX|%s" % _cap] = (dict(LIVE_ENV, **{MH.OPEN_RECOVERY_CAP_ENV: _cap, WWI.ENV: "ON",
                                                    WWI.PARAMS_ENV: json.dumps({"risk_budget_usd": "0.40",
                                                                                "clip_max_qty": "0.50",
                                                                                "max_adds": 20})}), None)
_only = [x for x in (os.environ.get("L5_OR_ONLY") or "").split(",") if x]
_models = [x for x in (os.environ.get("L5_OR_MODELS") or "THROUGH,QUEUE").split(",") if x]
ITEMS = [(c, m, w["slug"]) for c in CONFIGS for m in _models for w in RR.WS if not _only or c in _only]
_sh = os.environ.get("L5_OR_SHARD", "0/1").split("/")
ITEMS = [x for i, x in enumerate(ITEMS) if i % int(_sh[1]) == int(_sh[0])]


def _install_fills_l1(mp, w, model):
    """RR._install_fills with a 1 s placement latency instead of "live only once first seen at the next 5 s
    step": the order rests from (placement step time + 1 s) and every second since is evaluated (trades of that
    second and that second's book). Placement step time = the previous book read (orders are sent in that step)."""
    from tests import test_l5_btc5m_winwin_live_fix2 as F
    S, R = RR.S, RR.R
    st = {"last": None, "legs": {}}

    def _book(self, market):
        t = self.clock() - F.T0.timestamp()
        q = self.path(t)
        v = self.venue
        lo = st["last"] if st["last"] is not None else t
        st["last"] = t
        for oid, intent in list(v.by_oid.items()):
            if oid in v.full or oid in v.retired or intent.get("post_only") is not True:
                continue
            px = int(round(float(intent["price"]) * 100))
            leg = st["legs"].get(oid)
            s0 = int(lo)
            if leg is None:
                bk0 = w["book"][min(299, max(0, s0))]
                if bk0 is None:
                    continue
                leg = S.Leg(intent["side"], px, -1, bk0)
                st["legs"][oid] = leg
                s0 += 1                                        # 1 s placement latency
            hit = False
            for sec in range(s0 + 1, min(299, int(t)) + 1):
                bk = w["book"][sec]
                trades = [x for x in w["trades"] if sec - 1 < x[0] <= sec]
                if leg.step(1, bk if R.two_sided(bk) else None, trades, model):
                    hit = True
                    break
            if hit:
                v.fill(oid)
        return q
    mp.setattr(F.Sim, "_book", _book)


def _trace(sim, w):
    out = []
    for s in sim.steps():
        mh = s.get("maker_hybrid") or {}
        fb = mh.get("fallback") or {}
        plan = fb.get("plan") or {}
        ev = fb.get("eval") or {}
        p = mh.get("plan") or {}
        t = s.get("t_in_window_s")
        try:
            bk = w["book"][min(299, max(0, int(float(t))))]
        except (TypeError, ValueError):
            bk = None
        out.append({"t": t, "bid": None if bk is None else bk[0], "ask": None if bk is None else bk[1],
                    "ost": fb.get("open_state") or p.get("open_state"), "fb": fb.get("outcome"),
                    "why": plan.get("why"), "ask_l": plan.get("ask"), "cap_px": plan.get("cap_px"),
                    "pair_all_in": plan.get("pair_all_in"), "loss": plan.get("projected_loss_usd"),
                    "light": ev.get("light"), "heavy_avg": ev.get("heavy_avg"), "deadline": fb.get("deadline_s"),
                    "pwhy": p.get("why"), "worst": p.get("outstanding_worst_loss_usd"),
                    "want": [(x["side"], x["price"], x["qty"], x["kind"]) for x in (p.get("want") or [])]})
    return out


def _limits(res):
    """Approved limits on the HELD inventory at every step (the executor's own risk_fn enforces them on every
    outstanding set; this is the independent after-the-fact check on what was actually held)."""
    worst = {"unmatched_usd": D(0), "side_usd": D(0), "exposure_usd": D(0)}
    rows = res["orders"]
    for side in ("UP", "DOWN"):
        c = sum((D(str(r["filled"] or 0)) * D(str(r["price"])) for r in rows if r["side"] == side), D(0))
        worst["side_usd"] = max(worst["side_usd"], c)
    cu = sum((D(str(r["filled"] or 0)) * D(str(r["price"])) for r in rows), D(0))
    worst["exposure_usd"] = cu
    return {k: str(v) for k, v in worst.items()}


@pytest.mark.parametrize("cfg,model,slug", ITEMS)
def test_replay(tmp_path, monkeypatch, cfg, model, slug):
    w = RR.WBY[slug]
    env, params = CONFIGS[cfg]
    if model.endswith("_L1"):
        _install_fills_l1(monkeypatch, w, model[:-3])
    else:
        RR._install_fills(monkeypatch, w, model)
    if params is not None:
        monkeypatch.setattr(E, "MH_PARAMS", params)
    try:
        keep = {}
        res = E.run(tmp_path, monkeypatch, path=RR._path(w), arm="ON", extra_env=env,
                    pace=lambda sim: keep.setdefault("sim", sim))
        m = RR._metrics(res, w)
        m["trace"] = _trace(keep["sim"], w)
        m["orders"] = res["orders"]
        m["cancels"] = res["cancels"]
        m["inventory"] = res["inventory"]
        m["fees_usd"] = res["fees_usd"]
        m["payoff"] = res["payoff"]
        m["held"] = _limits(res)
        m["n_trades"] = len(w["trades"])
        err = None
    except Exception as exc:                                            # noqa: BLE001
        m, err = {}, "%s:%s" % (type(exc).__name__, str(exc)[:300])
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "replay_%s.jsonl" % os.environ.get("L5_OR_SHARD", "0/1").replace("/", "of")),
              "a") as fh:
        fh.write(json.dumps(dict(m, cfg=cfg, model=model, slug=slug, outcome=w["outcome"], error=err),
                            default=str) + "\n")
