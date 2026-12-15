"""CORE OPENING (maker both sides, wait, then a price-protected taker) on the recorded BTC5m windows, through the
production code path (OFFLINE; SIMULATED/REPLAY; not venue evidence; no live parity).

Same full-controller replay as analysis/l5/btc5m/open_reliability/replay_open.py (production runner + controller +
executor + maker-hybrid step on the e2e harness; recorded public book and tape; fill models THROUGH / QUEUE and
their 1 s placement-latency variants THROUGH_L1 / QUEUE_L1). Every arm runs the C104 lane setting: opening state
machine ON, late-cycle guard LATE 150, Win-Win inventory planner ON with {"risk_budget_usd": "0.05"}.

Arms (fixed before any result; the caps are the owner's list):
  BASE          today: recovery crosses at once on the first fill, all-in cap 0.98
  CORE|<cap>    L5_BTC5M_MH_OPEN_CORE_TAKER=ON, wait 20 s, L5_BTC5M_MH_OPEN_CORE_PAIR_CAP = 0.98 / 1.00 / 1.02 / 1.05 /
                1.10 / 1.20 / 1.31; per-order max loss unchanged at 0.10 (so at 0.50 shares a cap above 1.20 cannot
                be used in full: the loss check refuses first)
  W0|W5|W10|<cap> the same switch with a 0 / 5 / 10 s wait (only when named in L5_CO_ONLY)
  CORE60|<cap>  POST HOC sensitivity: CORE with a 60 s wait (only when named in L5_CO_ONLY)
  CORE_LR|<cap> CORE + the existing last resort when NEITHER leg filled (params taker_pair_last_resort,
                last_resort_after_s 20; H1 taker pair, its own cap min(cap, 1.06 = its code bound))

  L5_CO_OUT=<dir> L5_CO_SHARD=i/N [L5_CO_ONLY=..] [L5_CO_MODELS=..] python -m pytest -q -p tests.conftest \\
      -p no:cacheprovider analysis/l5/btc5m/core_open/replay_core.py --basetemp=<private>
"""
from __future__ import annotations

import functools
import json
import math
import os
import sys
from decimal import Decimal as D

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, "..", "open_reliability"))
sys.path.insert(0, os.path.join(_HERE, "..", "winwin_inventory"))
import replay_open as RO  # noqa: E402
import replay_ww as WW  # noqa: E402
from src import l5_btc5m_maker_hybrid as MH  # noqa: E402
from src import l5_btc5m_taker_open as TO  # noqa: E402
from src import l5_btc5m_ww_inventory as WWI  # noqa: E402
from tests import l5_btc5m_e2e_acceptance_harness as E  # noqa: E402
from tests import test_l5_btc5m_maker_hybrid as H  # noqa: E402

RR = RO.RR
OUT = os.environ.get("L5_CO_OUT", "/tmp/claude-0/s/528723647497/scratchpad/coreopen/replay")
C104 = dict(RO.LIVE_ENV, **{WWI.ENV: "ON", WWI.PARAMS_ENV: json.dumps({"risk_budget_usd": "0.05"})})
CAPS = ("0.98", "1.00", "1.02", "1.05", "1.10", "1.20", "1.31")
#: cfg -> (env, last resort?)
CONFIGS = {"BASE": (dict(C104), False)}
for _c in CAPS:
    _e = dict(C104, **{MH.OPEN_CORE_ENV: "ON", MH.OPEN_CORE_WAIT_ENV: "20", MH.OPEN_CORE_CAP_ENV: _c})
    CONFIGS["CORE|%s" % _c] = (_e, False)
    CONFIGS["CORE_LR|%s" % _c] = (_e, True)
    #: WAIT GRID (second brief): immediate, 5 s and 10 s waits (CORE|cap is the 20 s wait)
    for _w in ("0", "5", "10"):
        CONFIGS["W%s|%s" % (_w, _c)] = (dict(_e, **{MH.OPEN_CORE_WAIT_ENV: _w}), False)
    #: POST HOC sensitivity (added after the first table): the same switch with a 60 s wait
    CONFIGS["CORE60|%s" % _c] = (dict(_e, **{MH.OPEN_CORE_WAIT_ENV: "60"}), False)
_only = [x for x in (os.environ.get("L5_CO_ONLY") or "").split(",") if x]
_models = [x for x in (os.environ.get("L5_CO_MODELS") or "THROUGH_L1,QUEUE_L1").split(",") if x]
ITEMS = [(c, m, w["slug"]) for c in CONFIGS for m in _models for w in RR.WS
         if (not _only or c in _only) and (_only or not c.startswith(("CORE_LR", "CORE60", "W")))]
_sh = os.environ.get("L5_CO_SHARD", "0/1").split("/")
ITEMS = [x for i, x in enumerate(ITEMS) if i % int(_sh[1]) == int(_sh[0])]


def fee_up(q, p):
    return math.ceil(0.11 * q * p * (1 - p) * 100 - 1e-9) / 100.0


@pytest.mark.parametrize("cfg,model,slug", ITEMS)
def test_replay(tmp_path, monkeypatch, cfg, model, slug):
    w = RR.WBY[slug]
    env, lr = CONFIGS[cfg]
    if model.endswith("_L1"):
        RO._install_fills_l1(monkeypatch, w, model[:-3])
    else:
        RR._install_fills(monkeypatch, w, model)
    if lr:
        cap = min(D(cfg.split("|")[1]), TO.PAIR_CAP_MAX)
        monkeypatch.setattr(H, "_msim", functools.partial(H._msim, last_resort=True))
        monkeypatch.setattr(E, "MH_PARAMS", json.dumps(dict(json.loads(E.MH_PARAMS), taker_pair_last_resort=True,
                                                            last_resort_after_s=20)))
    try:
        keep = {}

        def pace(sim):
            keep.setdefault("sim", sim)
            if lr:
                monkeypatch.setenv(TO.PARAMS_ENV, json.dumps({"pair_cap": str(cap), "max_open_loss_usd": "0.10"}))
        res = E.run(tmp_path, monkeypatch, path=RR._path(w), arm="ON", extra_env=env, pace=pace)
        m = dict(RR._metrics(res, w), **WW._extra(res, w))
        tk = [o for o in res["orders"] if o["post_only"] is False and float(o["filled"] or 0) > 0]
        m["taker_orders"] = [(o["kind"], o["side"], o["price"], o["filled"], o["t"]) for o in tk]
        m["fees_up"] = round(sum(fee_up(float(o["filled"]), float(o["price"])) for o in tk), 2)
        m["fees_model"] = res["fees_usd"]
        m["net_up"] = None if m["net"] is None else round(float(m["net"]) + float(res["fees_usd"]) - m["fees_up"], 4)
        opens = {o["side"]: o for o in res["orders"] if o["kind"] == MH.KIND_OPEN and o["sent"]}
        inv = res["inventory"]
        m["core_taker"] = [(o["kind"], o["price"]) for o in tk if o["kind"] not in ("CYCLE_TAKER",)
                           and m.get("t_balanced") is not None and o["t"] is not None
                           and float(o["t"]) <= float(m["t_balanced"])]
        m["open_fill_t"] = {s: o.get("first_fill_t") for s, o in opens.items()}
        m["held"] = RO._limits(res)
        m["final"] = {s: inv[s] for s in inv}
        #: steps on which the window held ONE side only and no order of ours was resting on the other side
        #: (within 120 s of the opening): the maker leg "left absent"
        ab = nrec = 0
        for st in res["steps"]:
            qs = {k: D(str(v)) for k, v in st["inv"].items()}
            if m.get("open_t") is None or float(st["t"]) > float(m["open_t"]) + 120:
                continue
            one = [k for k in qs if qs[k] > 0 and qs[[x for x in qs if x != k][0]] == 0]
            if one:
                nrec += 1
                ab += not any(sd != one[0] for sd, _p in st["open"])
        m["recovery_steps"], m["light_absent_steps"] = nrec, ab
        fb = [(s.get("t_in_window_s"), ((s.get("maker_hybrid") or {}).get("fallback") or {}).get("outcome"),
               (((s.get("maker_hybrid") or {}).get("fallback") or {}).get("plan") or {}).get("why"),
               ((s.get("maker_hybrid") or {}).get("last_resort") or {}).get("outcome"))
              for s in keep["sim"].steps()]
        m["fb"] = [x for x in fb if x[1] not in (None, "NO_OPENING", "HANDED_OVER:OPENING_COMPLETE") or x[3]][:40]
        err = None
    except Exception as exc:                                            # noqa: BLE001
        m, err = {}, "%s:%s" % (type(exc).__name__, str(exc)[:300])
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "replay_%s.jsonl" % os.environ.get("L5_CO_SHARD", "0/1").replace("/", "of")),
              "a") as fh:
        fh.write(json.dumps(dict(m, cfg=cfg, model=model, slug=slug, outcome=w["outcome"], error=err),
                            default=str) + "\n")
