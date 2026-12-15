"""FULL-CONTROLLER REPLAY on recorded BTC5m windows (OFFLINE; SIMULATED/REPLAY; not venue evidence).

Drives the production runner + controller + executor + maker-hybrid step through the e2e acceptance harness
(tests/l5_btc5m_e2e_acceptance_harness.py: the live lane switches, the release arm ON, simulated venue with a
one-read cancel lag) with, per window:
  * the scripted book = the recorded UP book at that second (a one-sided book reads 0.00 / 1.00 -> unreadable);
  * maker fills from the recorded PUBLIC trade tape under a FILL MODEL (study.py: THROUGH / QUEUE), applied only to
    trades after the order was first seen resting; a crossed recorded book also fills;
  * crossing (taker) orders fill on submit at their limit (the harness's Taker), fee 0.11 x q x p x (1 - p);
  * settlement against the recorded outcome.

Run through pytest so the suite's isolation fixtures apply (tests/conftest.py loaded as a plugin):
  L5_OA2_OUT=<dir> L5_OA2_SHARD=i/N python -m pytest -q -p tests.conftest \\
      analysis/l5/btc5m/open_admission_v2/replay_recorded.py --basetemp=<private>
Each (config, window) is one test item writing one JSON line to <dir>/replay_<shard>.jsonl."""
from __future__ import annotations

import json
import os
import sys
from decimal import Decimal as D

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import recorded as R  # noqa: E402
import study as S  # noqa: E402
from src import l5_btc5m_maker_hybrid as MH  # noqa: E402
from tests import l5_btc5m_e2e_acceptance_harness as E  # noqa: E402
from tests import test_l5_btc5m_winwin_live_fix2 as F  # noqa: E402

ROOT = os.environ.get("L5_OA2_DATA", "/tmp/claude-0/s/528723647497/scratchpad/calib_dl")
CACHE = os.environ.get("L5_OA2_CACHE", "/tmp/claude-0/s/528723647497/scratchpad/oa2/rec.pkl")
OUT = os.environ.get("L5_OA2_OUT", "/tmp/claude-0/s/528723647497/scratchpad/oa2/replay")

ADM = {"a40_60": {}, "b30_70": {MH.OPEN_BAND_LO_ENV: "0.30", MH.OPEN_BAND_HI_ENV: "0.70"},
       "c20_80": {MH.OPEN_BAND_LO_ENV: "0.20", MH.OPEN_BAND_HI_ENV: "0.80"},
       "d_paircost": {MH.OPEN_ADMISSION_ENV: "PAIR_COST"}}


def configs():
    out = {"BASE_c557|a40_60|60": {"env": {}, "fallback": True}}
    for adm in ADM:
        for dl in (60, 120, 180):
            out["MM|%s|%d" % (adm, dl)] = {"env": dict(ADM[adm], **{MH.OPEN_BY_S_ENV: str(dl),
                                                                     MH.OPEN_STATES_ENV: "ON"}),
                                           "fallback": False}
            for cap in ("0.98", "1.02", "1.06", "1.10", "1.12"):
                if dl != 120 and cap != "0.98":
                    continue
                out["MT%s|%s|%d" % (cap, adm, dl)] = {"env": dict(ADM[adm], **{
                    MH.OPEN_BY_S_ENV: str(dl), MH.OPEN_STATES_ENV: "ON", MH.OPEN_RECOVERY_CAP_ENV: cap}),
                    "fallback": True}
    return out


CONFIGS = configs()
WS = R.complete(R.load(ROOT, CACHE)) if os.path.exists(CACHE) or os.path.isdir(ROOT) else []
ITEMS = [(c, m, w["slug"]) for c in CONFIGS for m in ("THROUGH", "QUEUE") for w in WS]
_sh = os.environ.get("L5_OA2_SHARD", "0/1").split("/")
ITEMS = [x for i, x in enumerate(ITEMS) if i % int(_sh[1]) == int(_sh[0])]
WBY = {w["slug"]: w for w in WS}


def _path(w):
    def path(t):
        i = min(299, max(0, int(t)))
        bk = w["book"][i]
        if not R.two_sided(bk):
            return {"bid": D("0.00"), "ask": D("1.00"), "age_s": 0.1}
        return R.dec_book(bk)
    return path


def _install_fills(mp, w, model):
    """Replace the harness venue's scripted-book fill rule with the recorded-tape fill model."""
    st = {"last": None, "legs": {}}

    def _book(self, market):
        t = self.clock() - F.T0.timestamp()
        q = self.path(t)
        v = self.venue
        lo = st["last"] if st["last"] is not None else t
        st["last"] = t
        trades = [x for x in w["trades"] if lo < x[0] <= t]
        i = min(299, max(0, int(t)))
        bk = w["book"][i]
        for oid, intent in list(v.by_oid.items()):
            if oid in v.full or oid in v.retired or intent.get("post_only") is not True:
                continue
            px = int(round(float(intent["price"]) * 100))
            leg = st["legs"].get(oid)
            if leg is None:
                if bk is None:
                    continue
                leg = S.Leg(intent["side"], px, -1, bk)
                leg.seen_t = t
                st["legs"][oid] = leg
                continue                      # fills only from trades after it is first seen
            hit = leg.step(1, bk if R.two_sided(bk) else None, trades, model)
            if hit:
                v.fill(oid)
        return q
    mp.setattr(F.Sim, "_book", _book)


def _metrics(res, w):
    out = w["outcome"]
    rows = res["orders"]
    init_k = (MH.KIND_OPEN, "FALLBACK", "MH_FALLBACK", "TAKER_OPEN_COMPLETE")

    def fee(r):
        if r["post_only"] is not False:
            return D(0)
        p, q = D(str(r["price"])), D(str(r["filled"] or "0"))
        return D("0.11") * q * p * (1 - p)

    def pnl(rs):
        return sum(((D(str(r["filled"] or "0")) if r["side"] == out else D(0))
                    - D(str(r["filled"] or "0")) * D(str(r["price"])) - fee(r) for r in rs), D(0))
    #: INITIAL ACQUISITION = every order placed before the window's inventory first balanced with both sides > 0
    #: (the opening, its fallback taker, maker completion rungs -- and, with the state machine OFF, any same-side
    #: add made before then); never balanced: every order of the window
    t_bal = next((s["t"] for s in res["steps"] if D(s["inv"]["UP"]) == D(s["inv"]["DOWN"]) > 0), None)
    init = [r for r in rows if t_bal is None or r["t"] is None or D(str(r["t"])) < D(str(t_bal))]
    rest = [r for r in rows if r not in init]
    iq = {s: sum((D(str(r["filled"] or "0")) for r in init if r["side"] == s), D(0)) for s in ("UP", "DOWN")}
    inv = res["inventory"]
    qu, qd = D(inv["UP"]["qty"]), D(inv["DOWN"]["qty"])
    total = D(res["payoff"][out]) if out else None
    return {"opened": any(r["kind"] == MH.KIND_OPEN and r["sent"] for r in rows),
            "open_px": {r["side"]: r["price"] for r in rows if r["kind"] == MH.KIND_OPEN and r["sent"]},
            "open_t": next((r["t"] for r in rows if r["kind"] == MH.KIND_OPEN and r["sent"]), None),
            "init_qty": {k: str(v) for k, v in iq.items()},
            "init_complete": t_bal is not None,
            "init_one_leg": t_bal is None and (qu > 0 or qd > 0),
            "init_taker": any(r["post_only"] is False and D(str(r["filled"] or 0)) > 0 for r in init),
            "init_same_side_adds": sum(1 for r in init if r["kind"] in ("MH_LADDER_DOWN", "MH_INIT")
                                       and D(str(r["filled"] or 0)) > 0),
            "t_balanced": t_bal,
            "init_pnl": str(pnl(init)), "subsequent_pnl": str(pnl(rest)),
            "taker_fees": str(sum((fee(r) for r in rows), D(0))),
            "final_qty": {"UP": str(qu), "DOWN": str(qd)}, "unmatched_qty": str(abs(qu - qd)),
            "net": None if total is None else str(total),
            "same_side_before_complete": None,
            "cycles_completed": len([c for c in res["cycles"] if c["status"] == "COMPLETED"]),
            "resv_violations": len(res["resv_violations"])}


@pytest.mark.parametrize("cfg,model,slug", ITEMS)
def test_replay(tmp_path, monkeypatch, cfg, model, slug):
    w = WBY[slug]
    c = CONFIGS[cfg]
    _install_fills(monkeypatch, w, model)
    if not c["fallback"]:
        #: maker/maker: the same armed package, with the opening taker fallback switch read as OFF
        monkeypatch.setattr(MH, "fallback_on", lambda env=None: False)
    try:
        res = E.run(tmp_path, monkeypatch, path=_path(w), arm="ON", extra_env=c["env"])
        m = _metrics(res, w)
        err = None
    except Exception as exc:                                            # noqa: BLE001
        m, err = {}, "%s:%s" % (type(exc).__name__, str(exc)[:200])
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "replay_%s.jsonl" % os.environ.get("L5_OA2_SHARD", "0/1").replace("/", "of")),
              "a") as fh:
        fh.write(json.dumps(dict(m, cfg=cfg, model=model, slug=slug, outcome=w["outcome"], error=err),
                            default=str) + "\n")
