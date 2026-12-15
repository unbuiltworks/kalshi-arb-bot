"""REPLAY of recorded BTC5m book paths through the e2e acceptance harness: guard OFF vs LATE 60/90/120/150 s vs
ADAPTIVE, under two fill models. SIMULATED / REPLAY ONLY: fill-model parity with live is NOT established.

Paths: book-only JSON written by analysis/l5/btc5m/late_cycle_guard/extract_paths.py from saved Railway exports
(`L5_BTC5M_STEP` lines: t_in_window_s and the UP book). Default: every analysis/l5/btc5m/late_cycle_guard/paths/
*.json; $L5_CGR_PATHS (comma-separated) overrides. A window is replayed when it has >= 10 recorded books and its
first book is at t <= 30 s (so the opening can be priced from a recorded book); others are listed as skipped.

The book at simulated time t is the LAST recorded book at or before t (the first one before it; a step without a
two-sided book keeps the previous one). The harness's own orders are not in the recorded book; the recorded book
does contain the live lane's orders of that window (a small, unmodelled self-impact).

FILL MODELS (a resting maker BUY at price px on side s; the side's bid/ask are the recorded UP book or its
complement):
  TOUCH     the harness default: fills when the side's ask <= px or its bid < px (a seller reached the price,
            or the market traded through it). For a bid resting below the touch these coincide.
  THROUGH2  fills only when the side's bid <= px - 2 ticks (the market traded at least two ticks through our
            level): a queue-position / adverse-selection proxy -- touching or one tick through does not fill us.
  NEAR1     fills when the side's ask <= px + 1 tick or its bid <= px: an optimistic model for fills that happen
            between two recorded books (~5.5 s apart). On the c99 1425z window it detects 6 of the 7 live maker
            fills on the recorded books, TOUCH and THROUGH2 detect 2 (pcomplete.py --fills).
  PARTIAL   TOUCH, but each step on which the condition holds fills only half of the order's remaining quantity
            (at least 0.01): partial fills, the remainder needs the market to stay there.

Per run: completed cycles, payoff vector (if UP / if DOWN, net of the harness fee model), final floor, a
last-book outcome PROXY (UP iff the last recorded UP mid > 0.5; NOT a settlement) and the payoff under it,
filled / matched quantity, guard refusals. $L5_CGR_OUT receives the JSON; render_replay.py tabulates it."""
from __future__ import annotations

import glob
import json
import os
from decimal import ROUND_DOWN, Decimal as D

import pytest

from src import l5_btc5m_cycle_profit_guard as CG
from tests import l5_btc5m_e2e_acceptance_harness as E
from tests import test_l5_btc5m_cycle_profit_guard_e2e as G

UP, DN = "UP", "DOWN"
HERE = os.path.dirname(os.path.abspath(__file__))
PATH_DIR = os.path.join(HERE, "..", "analysis", "l5", "btc5m", "late_cycle_guard", "paths")


def _guard(mode, late="90", **kw):
    env = {CG.GUARD_ENV: "ON", CG.MODE_ENV: mode, CG.LATE_ENV: late}
    env.update(kw)
    return env


ARMS = {"OFF": {}, "LATE_60": _guard("LATE", "60"), "LATE_90": _guard("LATE", "90"),
        "LATE_120": _guard("LATE", "120"), "LATE_150": _guard("LATE", "150"),
        "ADAPTIVE": _guard("ADAPTIVE")}
FILL_MODELS = ("TOUCH", "THROUGH2", "NEAR1", "PARTIAL")


def _load():
    files = [p for p in os.environ.get("L5_CGR_PATHS", "").split(",") if p] or \
        sorted(glob.glob(os.path.join(PATH_DIR, "*.json")))
    wins, skipped = {}, {}
    for f in files:
        with open(f) as fh:
            doc = json.load(fh)
        for mk, w in doc.items():
            st = [s for s in w["steps"] if s[1] is not None and s[2] is not None]
            if len(st) < 10 or st[0][0] > 30:
                skipped[mk] = "books=%d first_t=%s" % (len(st), st[0][0] if st else None)
                continue
            wins[mk] = dict(w, steps=st, file=os.path.basename(f))
    return wins, skipped


WINDOWS, SKIPPED = _load()


class Path:
    """Recorded books as a harness path: the last book at or before t."""

    def __init__(self, steps):
        self.ts = [s[0] for s in steps]
        self.bk = [(D(str(s[1])).quantize(E.CENT), D(str(s[2])).quantize(E.CENT)) for s in steps]

    def __call__(self, t):
        i = 0
        for j, t0 in enumerate(self.ts):
            if t0 <= t:
                i = j
            else:
                break
        b, a = self.bk[i]
        b = max(E.CENT, min(b, D("0.98")))
        a = max(b + E.CENT, min(a, D("0.99")))
        return {"bid": b, "ask": a, "age_s": 0.1}


def _fill_model(mp, model):
    if model == "TOUCH":
        return

    def _book(self, market):
        q = self.path(self.clock() - E.F.T0.timestamp())
        bid, ask = D(q["bid"]), D(q["ask"])
        v = self.venue
        for oid, intent in list(v.by_oid.items()):
            if oid in v.full or oid in v.retired:
                continue
            px = D(str(intent["price"]))
            side_bid = bid if intent["side"] == UP else D(1) - ask
            side_ask = ask if intent["side"] == UP else D(1) - bid
            if model == "THROUGH2":
                if side_bid <= px - 2 * E.CENT:
                    v.fill(oid)
            elif model == "NEAR1":
                if side_ask <= px + E.CENT or side_bid <= px:
                    v.fill(oid)
            elif side_ask <= px or side_bid < px:
                want = D(str(intent["qty"]))
                cur = D(str(v.cum.get(oid) or "0"))
                new = cur + max(E.CENT, ((want - cur) / 2).quantize(E.CENT, rounding=ROUND_DOWN))
                v.fill(oid, None if new >= want else new)       # the venue's fill() takes the CUMULATIVE qty
        return q
    mp.setattr(E.F.Sim, "_book", _book)


RESULTS: dict = {}


def _dump():
    p = os.environ.get("L5_CGR_OUT")
    if p:
        with open(p, "w") as fh:
            json.dump({"results": RESULTS, "skipped": SKIPPED,
                       "windows": {k: {"file": w["file"], "books": len(w["steps"]),
                                       "t_first": w["steps"][0][0], "t_last": w["steps"][-1][0],
                                       "outcome_settled": w.get("outcome")} for k, w in WINDOWS.items()}},
                      fh, default=str, sort_keys=True, indent=1)


def run_one(tmp_path, mp, mk, arm, model):
    w = WINDOWS[mk]
    for k in CG.ALL_ENVS:
        mp.delenv(k, raising=False)
    _fill_model(mp, model)
    floors: list = []
    res = E.run(tmp_path, mp, path=Path(w["steps"]), arm="ON", extra_env=dict(ARMS[arm]),
                pace=G._recorder(floors))
    m = G._metrics(res, floors)
    last = w["steps"][-1]
    proxy = UP if (last[1] + last[2]) / 2 > 0.5 else DN
    m["outcome_proxy"] = proxy
    m["outcome_settled"] = w.get("outcome")
    m["payoff_at_proxy"] = m["payoff"][proxy]
    m["one_legged_final"] = D(res["inventory"][UP]["qty"]) != D(res["inventory"][DN]["qty"])
    return res, m


@pytest.mark.skipif(not WINDOWS, reason="no recorded paths")
@pytest.mark.parametrize("model", FILL_MODELS)
@pytest.mark.parametrize("arm", list(ARMS))
@pytest.mark.parametrize("mk", sorted(WINDOWS) or ["none"])
def test_replay(tmp_path, monkeypatch, mk, arm, model):
    res, m = run_one(tmp_path, monkeypatch, mk, arm, model)
    RESULTS.setdefault(mk, {}).setdefault(model, {})[arm] = m
    _dump()
    for r in m["guard_refusals"]:
        assert r["action"] == "INIT", r
    for p in res["places"]:
        assert not any("CYCLE_PROFIT_GUARD" in (x or "") for x in p["refused"]), p
    assert not res["resv_violations"]
    if arm == "OFF":
        assert not m["guard_refusals"]
