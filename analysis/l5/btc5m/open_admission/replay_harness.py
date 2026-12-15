"""OPENING-ADMISSION REPLAY HARNESS (OFFLINE, MODELLED: nothing here is a fill, a settlement or realized profit).

Drives the PRODUCTION maker-hybrid stack (runner + controller + executor + set step + MH planner, taker opening
fallback on, exactly the `tests/test_l5_btc5m_maker_hybrid._msim` rig) through each recorded window of
`paths.json`, under one opening-admission policy, and appends one JSON row per window to $OA_OUT.

Environment (all read once):
  OA_POLICY   BAND_40_60 (the existing controller) | BAND_30_70 | BAND_20_80 | PAIR_ECON
  OA_FILL     HAZ (calibrated hazard, the econ study's fillmodel_coef.json) | THROUGH (fills only when the market
              trades through our price by >= 1 tick) | TOUCH (fills when a seller reaches our price)
  OA_BRACKET  pess | central | opt (HAZ only: odds x0.6 / x1.0 / x1.6 on passive fills, g >= 1)
  OA_SEED     int, common random numbers: one uniform per (window, seed, side, price, 5.3 s bucket), identical
              across policies, so paired differences are not seed noise
  OA_LAT      seconds of decision staleness: the executor prices on the book LAT s old while fills, post-only
              rejection and adverse-selection markouts use the current book (0 = the calibrated live regime)
  OA_SETS     comma list of paths.json sets (LIVE150, DEC0405, MHLIVE)

FILL MODEL (HAZ). Per runner step interval (t0, t1], each resting post-only bid fills in full with probability
h(g, px, side, t0, dt), g = min(own-side best bid at t0 and t1) - px in ticks (DOWN's bid = 1 - UP ask), the
logistic hazard fitted on 3,773 live intervals of our own orders (econ study, 2026-12-14; held-out expected
81.6 vs 75 actual fills). A post-only bid that would cross the current book when it first rests is REJECTED
(cancelled), as the venue does. Crossing (taker fallback) orders fill in full at their limit at once (optimistic).
LIMITS: the rig's campaign package (S0): window loss 0.50, unmatched 0.40, exposure 2.00, daily 5.00, campaign
2.00. MH params: the 2026-12-15 1400z campaign's: CYCLE, ld_max_adds 1, pair_ceiling 0.96, completion_ceiling
0.98, rung_margins 0.04/0.06/0.12.

Run (from the repo root; the suite's conftest supplies the test mandate/release-pin fixtures):
    OA_POLICY=PAIR_ECON OA_OUT=/tmp/x.jsonl python3 -m pytest -q -p no:cacheprovider -p tests.conftest \
    analysis/l5/btc5m/open_admission/replay_harness.py      (or run_grid.sh for the whole grid)
"""
from __future__ import annotations

import bisect
import hashlib
import json
import math
import os

import pytest
from decimal import Decimal as D

from src import l5_btc5m_maker_hybrid as MH
from tests import test_l5_btc5m_maker_hybrid as H
from tests import test_l5_btc5m_winwin_live_fix2 as F

HERE = os.path.dirname(os.path.abspath(__file__))
PATHS = json.load(open(os.path.join(HERE, "paths.json")))
POLICY = os.environ.get("OA_POLICY", "BAND_40_60")
FILL = os.environ.get("OA_FILL", "HAZ")
BRACKET = os.environ.get("OA_BRACKET", "central")
SEED = int(os.environ.get("OA_SEED", "0"))
LAT = float(os.environ.get("OA_LAT", "0"))
SETS = set((os.environ.get("OA_SETS") or "LIVE150,DEC0405,MHLIVE").split(","))
OUT = os.environ.get("OA_OUT", os.path.join(HERE, "out.jsonl"))
ONLY = os.environ.get("OA_ONLY")

BASE_PARAMS = {"ladder_mode": "CYCLE", "ld_max_adds": 1, "pair_ceiling": "0.96", "completion_ceiling": "0.98",
               "rung_margins": ["0.04", "0.06", "0.12"]}
POLICIES = {"BAND_40_60": ({}, {}),
            "BAND_30_70": ({"open_band": ["0.30", "0.70"]}, {}),
            "BAND_20_80": ({"open_band": ["0.20", "0.80"]}, {}),
            "PAIR_ECON": ({}, {MH.OPEN_ADMISSION_ENV: MH.OPEN_ADMISSION_PAIR_ECON}),
            #: parity only: closest params to the 0210z campaign's lane 455e6e7f (first rung margin 0.02)
            "LIVE455": ({"rung_margins": ["0.02", "0.06", "0.12"]}, {})}
#: econ/fillmodel_coef.json (TRAIN fit): [1, max(g,0) capped 8, g<=0, g<=-1, px<0.20, DOWN, t<60, g>=7]
COEF = [0.6203540155531124, -0.5828151899877888, 0.05155982807758768, 2.008269619836914, -1.313893538734724,
        -0.338118462489949, 0.054806717580856056, -1.6695217696520597]
MULT = {"pess": 0.6, "central": 1.0, "opt": 1.6}[BRACKET]
TICK = 0.01


def hazard(g, px, side, t, dt):
    gp = min(max(g, 0), 8)
    x = [1.0, gp, 1.0 if g <= 0 else 0.0, 1.0 if g <= -1 else 0.0, 1.0 if px < 0.20 else 0.0,
         1.0 if side == "DOWN" else 0.0, 1.0 if t < 60 else 0.0, 1.0 if g >= 7 else 0.0]
    z = sum(a * b for a, b in zip(x, COEF))
    p = 1 / (1 + math.exp(-z))
    p = 1 - (1 - p) ** (max(dt, 0.5) / 5.3)
    if MULT != 1.0 and g >= 1:
        o = p / (1 - p) * MULT if p < 1 else 1e9
        p = o / (1 + o)
    return min(max(p, 0.0), 0.999)


def crn(*key):
    h = hashlib.sha256(("|".join(str(k) for k in key)).encode()).digest()
    return int.from_bytes(h[:8], "big") / 2.0 ** 64


def mkpath(rows):
    ts = [r[0] for r in rows]

    def at(t):
        i = bisect.bisect_right(ts, t) - 1
        return rows[i] if i >= 0 else None      # no book before the first recorded sample (no look-ahead)
    return at


def own(side, row):
    """(bid, ask) of `side` in its own terms from an UP-terms row."""
    b, a = row[1], row[2]
    return (b, a) if side == "UP" else (round(1 - a, 4), round(1 - b, 4))


def mid(side, row):
    b, a = own(side, row)
    return (b + a) / 2


class AuthBook:
    """The authenticated socket the runner prices and sizes on: the (possibly stale) recorded book, with the
    recorded touch sizes (absent size stays absent)."""

    def __init__(self, quote):
        self.quote, self.calls = quote, 0

    def snapshot(self, slug):
        self.calls += 1
        r = self.quote()
        if r is None:
            return {"bid": None, "ask": None, "bid_shares": None, "ask_shares": None,
                    "book_updates": str(self.calls), "stream_age_s": "0.05",
                    "market_state": "MARKET_STATE_OPEN", "source": "authenticated_ws"}
        return {"bid": "%.4f" % r[1], "ask": "%.4f" % r[2],
                "bid_shares": None if r[3] is None else "%.4f" % r[3],
                "ask_shares": None if r[4] is None else "%.4f" % r[4],
                "book_updates": str(self.calls), "stream_age_s": "0.05",
                "market_state": "MARKET_STATE_OPEN", "source": "authenticated_ws"}


def windows():
    ws = sorted(w for w, v in PATHS.items() if v["set"] in SETS)
    if ONLY:
        ws = [w for w in ws if w in ONLY.split(",")]
    return ws


@pytest.mark.parametrize("w", windows())
def test_window(w, tmp_path, monkeypatch):
    info = PATHS[w]
    rows = [tuple(r) for r in info["path"]]
    P = mkpath(rows)
    monkeypatch.setattr(os, "fsync", lambda fd: None)        # durability is not under test; ~5x faster
    extra, env = POLICIES[POLICY]
    monkeypatch.delenv(MH.OPEN_ADMISSION_ENV, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    t0 = F.T0.timestamp()

    def path(t):
        r = P(t - LAT)
        if r is None:
            return {"bid": None, "ask": None, "age_s": 0.1}
        return {"bid": D("%.4f" % r[1]), "ask": D("%.4f" % r[2]), "age_s": 0.1}

    sim = H._msim(tmp_path, monkeypatch, path=path, fallback=True, params=json.dumps(dict(BASE_PARAMS, **extra)))
    v = sim.venue
    st = {"prev": None, "seen": {}}
    fills, rejects = [], []

    def book(market):
        now = sim.clock()
        tw = now - t0
        fresh = P(tw)
        if fresh is None:
            return path(tw)
        prev_t, prev_row = st["prev"] if st["prev"] else (tw, fresh)
        for oid, it in list(v.by_oid.items()):
            if oid in v.full or oid in v.retired or it.get("post_only") is not True:
                continue
            side, px = it["side"], float(str(it["price"]))
            if oid not in st["seen"]:
                st["seen"][oid] = prev_t
                # post-only rejection: would cross the book it rests on
                if px >= own(side, prev_row)[1] - 1e-9:
                    v.retired.add(oid)
                    rejects.append({"t": round(prev_t, 1), "side": side, "px": px})
                    continue
            b0, b1 = own(side, prev_row)[0], own(side, fresh)[0]
            a0, a1 = own(side, prev_row)[1], own(side, fresh)[1]
            hit = False
            if FILL == "HAZ":
                g = int(round((min(b0, b1) - px) / TICK))
                u = crn(w, SEED, side, "%.2f" % px, int(prev_t // 5.3))
                hit = u < hazard(g, px, side, prev_t, max(tw - prev_t, 0.5))
            elif FILL == "THROUGH":
                hit = min(a0, a1) <= px - TICK + 1e-9 or min(b0, b1) <= px - TICK + 1e-9
            else:   # TOUCH
                hit = min(a0, a1) <= px + 1e-9 or min(b0, b1) < px - 1e-9
            if hit:
                v.fill(oid)
                fills.append({"t": round(tw, 1), "side": side, "px": px, "qty": float(str(it["qty"])),
                              "maker": True, "m0": mid(side, fresh), "m30": mid(side, P(tw + 30)),
                              "m60": mid(side, P(tw + 60))})
        st["prev"] = (tw, fresh)
        return path(tw)

    sim._book = book
    sim.session.book_fn = book
    v.ws_book = AuthBook(lambda: P(sim.clock() - t0 - LAT))
    real_submit = v.submit

    def submit(intent):
        ack = real_submit(intent)
        if intent.get("post_only") is False:
            tw = sim.clock() - t0
            fills.append({"t": round(tw, 1), "side": intent["side"], "px": float(str(intent["price"])),
                          "qty": float(str(intent["qty"])), "maker": False, "m0": mid(intent["side"], P(tw)),
                          "m30": mid(intent["side"], P(tw + 30)), "m60": mid(intent["side"], P(tw + 60))})
        return ack
    v.submit = submit
    sim.taker.sim = sim
    sim.session.run()
    # what the opening did (first MH_OPEN sends) and why it waited
    whys = []
    for s in sim.steps():
        mh = s.get("maker_hybrid") or {}
        pl = mh.get("plan") if isinstance(mh.get("plan"), dict) else {}
        tw = s.get("t_in_window_s")
        op = pl.get("opening") if isinstance(pl.get("opening"), dict) else {}
        whys.append([None if tw is None else round(float(tw), 1), pl.get("why"), op.get("why"),
                     op.get("mid", {}).get("UP") if isinstance(op.get("mid"), dict) else None])
    inv = sim.ex.inventory(F.M0)
    up, dn = float(str(inv["UP"]["qty"])), float(str(inv["DOWN"]["qty"]))
    cu, cd = float(str(inv["UP"]["cost"])), float(str(inv["DOWN"]["cost"]))
    o = info["outcome"]
    payout = up if o == "UP" else dn
    m = min(up, dn)
    pair_cost = (cu / up if up else 0) + (cd / dn if dn else 0)
    matched_pnl = m * (1 - pair_cost) if m > 0 else 0.0
    net = payout - cu - cd
    res = {"w": w, "set": info["set"], "outcome": o, "outcome_src": info["outcome_src"], "policy": POLICY,
           "fill": FILL, "bracket": BRACKET, "seed": SEED, "lat": LAT,
           "up": up, "dn": dn, "cost": cu + cd, "net": net, "matched": m, "matched_pnl": matched_pnl,
           "resid_qty": abs(up - dn), "resid_pnl": net - matched_pnl,
           "sent": len(v.sent), "sent_post_only": sum(1 for s in v.sent if s.get("post_only") is True),
           "taker_sent": sum(1 for s in v.sent if s.get("post_only") is False),
           "rejects": len(rejects), "fills": fills, "whys": whys}
    if os.environ.get("OA_DEBUG"):
        import collections
        print(collections.Counter((str(e.get("action")), str(e.get("why"))[:90]) for e in sim.steps()).most_common(6))
        print([e for e in sim.session.events if e["kind"] == "L5_BTC5M_START"][:1])
        print(str(sim.steps()[:1])[:3000])
    with open(OUT, "a") as fh:
        fh.write(json.dumps(res) + "\n")
