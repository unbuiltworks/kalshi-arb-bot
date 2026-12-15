"""POST-OPENING CYCLE CONTRIBUTION on recorded BTC5m windows (OFFLINE; SIMULATED/REPLAY; not venue evidence; no
live parity shown for this replay).

Same full-controller replay as analysis/l5/btc5m/open_admission_v2/replay_recorded.py (production runner +
controller + executor + maker-hybrid step on the e2e harness; recorded public book and trade tape; THROUGH / QUEUE
fill models), one arm per late-cycle-guard setting. Every arm: L5_BTC5M_MH_OPEN_STATES=ON, opening taker fallback
on, recovery cap default 0.98, band 0.40/0.60, open_by_s 60, CYCLE, ld_max_adds 1 (harness MH_PARAMS).

  L5_CLR_OUT=<dir> L5_CLR_SHARD=i/N python -m pytest -q -p tests.conftest \\
      analysis/l5/btc5m/cycle_leg_risk/replay_cycles.py --basetemp=<private>
"""
from __future__ import annotations

import json
import os
import sys
from decimal import Decimal as D

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "open_admission_v2"))
import replay_recorded as RR  # noqa: E402
from src import l5_btc5m_cycle_profit_guard as CG  # noqa: E402
from src import l5_btc5m_maker_hybrid as MH  # noqa: E402
from tests import l5_btc5m_e2e_acceptance_harness as E  # noqa: E402

OUT = os.environ.get("L5_CLR_OUT", "/tmp/claude-0/s/528723647497/scratchpad/clr/replay")
BASE = {MH.OPEN_STATES_ENV: "ON"}


def _g(mode, **kw):
    e = dict(BASE, **{CG.GUARD_ENV: "ON", CG.MODE_ENV: mode})
    if "retain" in kw:
        e[CG.RETAIN_ENV] = kw["retain"]
    if "late" in kw:
        e[CG.LATE_ENV] = kw["late"]
    return e


CONFIGS = {
    "0_GUARD_OFF": {"env": dict(BASE)},                          # reference only (c2c8bb95 code, guard unset)
    "1_BASE_LATE150": {"env": _g("LATE", late="150")},           # as live
    "2_NO_CYCLES_LATE300": {"env": _g("LATE", late="300")},      # existing switch: no new cycle once locked > 0
    "2H_NO_CYCLES_HARD": {"env": _g("LATE", late="300"), "hard": True},  # study-only: every MH_INIT refused
    "3_SINGLE_LEG_R0": {"env": _g("SINGLE_LEG", retain="0")},
    "4_SINGLE_LEG_R0.5": {"env": _g("SINGLE_LEG", retain="0.5")},
    "5_BOTH_LATE150": {"env": _g("BOTH", retain="0", late="150")},
    #: sensitivity only: the SINGLE_LEG test with initiating legs small enough to pass it after one 0.95 opening
    #: pair (0.04 x 0.60 = 0.024 <= 0.025). cycle_qty is an existing MH param; NOT a recommended setting.
    "6_SINGLE_LEG_R0_CYCLEQTY0.04": {"env": _g("SINGLE_LEG", retain="0"), "params": {"cycle_qty": "0.04"}},
}
ITEMS = [(c, m, w["slug"]) for c in CONFIGS for m in ("THROUGH", "QUEUE") for w in RR.WS
         if not os.environ.get("L5_CLR_ONLY") or c in os.environ["L5_CLR_ONLY"].split(",")]
_sh = os.environ.get("L5_CLR_SHARD", "0/1").split("/")
ITEMS = [x for i, x in enumerate(ITEMS) if i % int(_sh[1]) == int(_sh[0])]


def _watch_guard(mp, log, hard):
    real = CG.verdict

    def verdict(**k):
        v = real(**k)
        d = v.get("detail") or {}
        log.append({"remaining_s": None if k.get("remaining_s") is None else str(k["remaining_s"]),
                    "ok": bool(v.get("ok")), "reason": v.get("reason"), "locked": d.get("locked"),
                    "locked_worst": d.get("locked_worst"),
                    "single_would_refuse": (d.get("single_leg") or {}).get("would_refuse"),
                    "late_would_refuse": (d.get("late") or {}).get("would_refuse"),
                    "legs": [(x[0], str(x[2])) for x in k.get("legs") or ()],
                    "worst_if_alone": [x["worst_if_alone"] for x in (d.get("single_leg") or {}).get("legs", [])]})
        if hard and v.get("ok"):
            v = dict(v, ok=False, reason="STUDY:NO_CYCLES")
            log[-1].update(ok=False, reason="STUDY:NO_CYCLES")
        return v
    mp.setattr(CG, "verdict", verdict)


def _cycle_metrics(res):
    cyc = [c for c in res["cycles"] if int(c["cycle"]) > 1]
    init = [r for r in res["orders"] if r["kind"] == MH.KIND_INIT and r["sent"]]

    def any_fill(c):
        return any(D(str(v)) > 0 for v in (c.get("filled") or {}).values())
    return {"post_cycles_started": len({r["cycle"] for r in init}),
            "post_cycles_filled": sum(1 for c in cyc if any_fill(c)),
            "post_cycles_completed": sum(1 for c in cyc if c["status"] == "COMPLETED"),
            "post_cycles_one_leg": sum(1 for c in cyc if c["status"] == "ABANDONED"),
            "init_orders_sent": len(init)}


@pytest.mark.parametrize("cfg,model,slug", ITEMS)
def test_replay(tmp_path, monkeypatch, cfg, model, slug):
    w = RR.WBY[slug]
    c = CONFIGS[cfg]
    RR._install_fills(monkeypatch, w, model)
    glog = []
    _watch_guard(monkeypatch, glog, c.get("hard", False))
    if c.get("params"):
        monkeypatch.setattr(E, "MH_PARAMS", json.dumps(dict(json.loads(E.MH_PARAMS), **c["params"])))
    try:
        res = E.run(tmp_path, monkeypatch, path=RR._path(w), arm="ON", extra_env=c["env"])
        m = dict(RR._metrics(res, w), **_cycle_metrics(res))
        err = None
    except Exception as exc:                                            # noqa: BLE001
        m, err = {}, "%s:%s" % (type(exc).__name__, str(exc)[:200])
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "replay_%s.jsonl" % os.environ.get("L5_CLR_SHARD", "0/1").replace("/", "of")),
              "a") as fh:
        fh.write(json.dumps(dict(m, cfg=cfg, model=model, slug=slug, outcome=w["outcome"], error=err, guard=glog),
                            default=str) + "\n")
