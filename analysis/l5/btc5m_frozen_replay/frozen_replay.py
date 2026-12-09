"""Offline driver for the FROZEN BTC5m lane controller (7c53618e == c4565cbc decision code). OFFLINE ONLY.

It calls the release's own code -- `l5_btc5m_controller.decide()` (core + Win-Win), the executor's
`effective_params`, `open_offset_arm`, `open_after_reject_block`, `auth_post_only_guard`,
`completion_taker_fault`, and the reference's `probability_up` -- on a virtual clock, and replaces
only the venue and the market inputs:

  * steps: the lane's own logged step schedule (times, BOOK_UNUSABLE flags, binding exposure ceiling)
    where the window has a lane log; otherwise a cadence template (median step offsets by index);
  * book at each step: recorder ladder top-of-book as of the step (tape B), or the lane's logged
    book in the INPUT mode used only to calibrate the configuration;
  * p_up: `probability_up` on the venue BRTI 1 s series with the bucket the poller would hold
    (floor(now - 1.35)), strike = venue priceToBeat, unavailable on a window's first step;
  * venue: decision -> venue latency (default 0.052 s); a post-only order is REJECTED when the ladder
    at venue receipt has the offer on its side at or below the price; otherwise it rests and FILLS at
    the first venue-time print (trade_time) at side-equivalent price <= limit (PRINT_ONLY_TOUCH);
    a cancel is effective at venue receipt (a print before that fills it, and the step's places are
    refused DECISION_STALE_FILL_DURING_CANCEL as in the executor); taker completions fill at the
    ask at venue receipt if ask <= limit, fee 0.11*p*(1-p) per share rounded up to the cent.

Sends nothing. Reads no credential and no environment of any deployed service: the lane
configuration is set in-process from its logged L5_BTC5M_EFFECTIVE_CONFIG plus the packaged
fixed vars (see CONFIG below).
"""
from __future__ import annotations

import bisect
import calendar
import datetime as dt
import json
import math
import os
import statistics as st
import sys
import time
from collections import defaultdict
from decimal import Decimal as D, ROUND_CEILING

CODE = os.environ.get("FROZEN_CODE")          # a `git archive 7c53618e src` tree
sys.path.insert(0, CODE)

#: The lane configuration (2026-12-08 campaigns). Sources: L5_BTC5M_EFFECTIVE_CONFIG (16:23Z, 17:42Z),
#: exp40 fixed_vars.json, the 20:50Z approval package (guard 30 s), STEP logs (open-offset ALTERNATE,
#: 1 tick; sizing/heavy-side reasons). Unattested values are marked; calibrated by INPUT mode only.
CONFIG = {
    "L5_BTC5M_CONTROLLER": "ON",
    "L5_BTC5M_ENTRY_MODE": "STRADDLE",
    "L5_BTC5M_STRADDLE_PRICE": "0.08",
    "L5_BTC5M_CLIP_USD": "0.05",
    "L5_BTC5M_STRADDLE_REPEAT": "YES",
    "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "0.30",
    "L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD": "0.10",
    "L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD": "0.20",
    "L5_BTC5M_STRADDLE_BOOK_RELATIVE": "YES",
    "L5_BTC5M_STRADDLE_JOIN_TICKS": "0",
    "L5_BTC5M_STRADDLE_REQUOTE_TICKS": "2",
    "L5_BTC5M_STRADDLE_LEG_MAX_AGE_S": "240",
    "L5_BTC5M_STRADDLE_PAIR_CEILING": "0.99",
    "L5_BTC5M_MAX_RESTING_ENTRIES": "4",
    "L5_BTC5M_MAX_ORDERS_PER_WINDOW": "50",
    "L5_BTC5M_COMPLETION_PAIR_COST": "0.96",
    "L5_BTC5M_STRADDLE_MAX_COMPLETED_PAIR_COST": "0.96",
    "L5_BTC5M_TAKER_COMPLETION": "YES",
    "L5_BTC5M_TAKER_COMPLETION_MAX_USD": "0.20",
    "L5_BTC5M_TAKER_MIN_MARGIN": "0.01",
    "L5_BTC5M_TAKER_SLIPPAGE_TICKS": "0",
    "L5_BTC5M_TAKER_FEE_COEF_FLOOR": "0.11",
    "L5_BTC5M_RECOVERY_TAKER": "0",
    "L5_BTC5M_STRADDLE_PAYOFF_SIZING": "ON",
    "L5_BTC5M_STRADDLE_STOP_ADD_BELOW_COST": "ON",
    "L5_BTC5M_STRADDLE_UNIFIED_SIZING": "ON",
    "L5_ACCOUNT_MAX_EXPOSURE_USD": "0.60",
    "L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS": "1",
    "L5_BTC5M_STRADDLE_OPEN_OFFSET_ARM": "ALTERNATE",
    "L5_BTC5M_WINWIN_DECIDE": "ON",
    "L5_BTC5M_OPEN_AFTER_REJECT_GUARD_S": "30",
    "L5_BTC5M_STEP_LOG_COMPLETION": "YES",
}
#: unattested for 2026-12-08; resolved by the INPUT-mode calibration (see README)
UNATTESTED = {"L5_BTC5M_STRADDLE_TRAJECTORY_DIP_USD": "0.02",
              "L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE": "YES",
              "L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_MIN_USD": None}


def setup_env(over=None):
    cfg = dict(CONFIG, **UNATTESTED)
    cfg.update(over or {})
    for k in list(os.environ):
        if k.startswith("L5_BTC5M_") or k.startswith("L5_ACCOUNT"):
            del os.environ[k]
    for k, v in cfg.items():
        if v is not None:
            os.environ[k] = v
    return cfg


from src import l5_btc5m_controller as C            # noqa: E402
from src import l5_btc5m_execution as X             # noqa: E402
from src import l5_btc_reference as REF             # noqa: E402

os.environ.setdefault(X.STRADDLE_FILL_MODEL_ENV, X.FILL_MODEL_TOKEN)
CONFIG[X.STRADDLE_FILL_MODEL_ENV] = X.FILL_MODEL_TOKEN

TICK = D("0.01")
#: calibrated on the 106 live orders (order level; disclosed): 13/17 rejects, 6 false
REJECT_PRINT_LOOKBACK_S = 0.5
EPS = 1e-9


def ep(s):
    s = s.replace("Z", "+00:00")
    return dt.datetime.fromisoformat(s[:26] + s[-6:] if "." in s and len(s.split(".")[1]) > 12 else s).timestamp()


def ws_of(m):
    t = m[-16:-1]
    return calendar.timegm(time.strptime(t, "%Y-%m-%d-%H%M"))


# ------------------------------------------------------------------ tape B
class Tape:
    def __init__(self, rec_dir, repull):
        import glob
        lad, tr = defaultdict(dict), defaultdict(dict)

        def take(tag, mk):
            for m, rows in mk.items():
                if "btc-updown-5m" not in m:
                    continue
                if tag == "L":
                    for x in rows:
                        if x.get("bid") is not None and x.get("ask") is not None:
                            bq = [q for p_, q in (x.get("bids") or []) if abs(float(p_) - float(x["bid"])) < 1e-9]
                            aq = [q for p_, q in (x.get("asks") or []) if abs(float(p_) - float(x["ask"])) < 1e-9]
                            lad[m][x["t"]] = (x["t"], float(x["bid"]), float(x["ask"]),
                                              float(bq[0]) if bq else None, float(aq[0]) if aq else None)
                else:
                    for x in rows:
                        if not x.get("trade_time"):
                            continue
                        k = (x["trade_time"], x["px"], x["qty"], x.get("dir"))
                        tr[m][k] = (ep(x["trade_time"]), float(x["px"]), float(x["qty"]), x.get("dir"))
        for f in sorted(glob.glob(rec_dir + "/rec_*.json")):
            for e in json.load(open(f))["deploy"]:
                msg = e["message"]
                for tag, k in (("PMUS_LADDER_ROWS ", "L"), ("PMUS_TRADE_ROWS ", "T")):
                    if msg.startswith(tag):
                        try:
                            take(k, json.loads(msg[len(tag):])["markets"])
                        except ValueError:
                            pass
        for line in open(repull):
            x = json.loads(line)
            take("L" if x["tag"] == "PMUS_LADDER_ROWS" else "T", x["p"]["markets"])
        self.L = {m: sorted(v.values()) for m, v in lad.items()}
        self.Lt = {m: [r[0] for r in v] for m, v in self.L.items()}
        self.T = {m: sorted(v.values()) for m, v in tr.items()}
        self.Tt = {m: [r[0] for r in v] for m, v in self.T.items()}

    def book(self, m, t):
        i = bisect.bisect_right(self.Lt.get(m, []), t) - 1
        return None if i < 0 else self.L[m][i]

    def crossing_print(self, m, side, px, t0, t1):
        """a venue-time print in [t0, t1] where a taker BOUGHT our side at side-equivalent price <= px,
        i.e. the offer on our side was at or below our price: a post-only BUY there is rejected"""
        ts = self.Tt.get(m, [])
        want = "buy" if side == C.UP else "sell"
        for i in range(bisect.bisect_left(ts, t0), len(ts)):
            t, p, _, d = self.T[m][i]
            if t > t1:
                return False
            if d == want and (p if side == C.UP else 1 - p) <= float(px) + EPS:
                return True
        return False

    def first_print(self, m, side, px, t0, t1):
        """first venue-time print in (t0, t1] at side-equivalent price <= px"""
        ts = self.Tt.get(m, [])
        for i in range(bisect.bisect_right(ts, t0), len(ts)):
            t, p = self.T[m][i][:2]
            if t > t1:
                return None
            if (p if side == C.UP else 1 - p) <= float(px) + EPS:
                return t
        return None


# ------------------------------------------------------------------ BRTI p_up
class Fv:
    def __init__(self, idx_path, meta_path):
        self.idx = {int(k): v for k, v in json.load(open(idx_path)).items()}
        self.meta = json.load(open(meta_path))

    def p_up(self, m, now, lag_rule=1.35):
        mt = self.meta[m]
        b = int(math.floor(now - lag_rule))
        ser = [(t, self.idx[t]) for t in range(b - 1000, b + 1) if t in self.idx]
        r = REF.probability_up(series=ser, strike=float(mt["ptb"]), window_end=ep(mt["we"]), now=now)
        return (r["p_up"], r.get("index_age_s")) if r.get("ok") else (None, None)

    def up_won(self, m):
        mt = self.meta[m]
        return float(mt["settle"]) >= float(mt["ptb"])


# ------------------------------------------------------------------ the lane on a virtual clock
class _P:                                             # what effective_params reads of `self`
    def __init__(self):
        self.params = C.Params()


def fee_taker(px, qty):
    f = D("0.11") * px * (1 - px) * qty
    return f.quantize(D("0.01"), rounding=ROUND_CEILING) if f > 0 else D(0)


class Lane:
    def __init__(self, m, tape, fv, *, lat=0.45, input_mode="TAPE", cancel_lat=None):
        self.m, self.tape, self.fv = m, tape, fv
        self.ws = ws_of(m)
        self.lat, self.clat = lat, (lat if cancel_lat is None else cancel_lat)
        self.input_mode = input_mode
        self.orders = []          # dicts
        self.log = []

    # venue truth for one order, lazily
    def _fill_time(self, o, until):
        if o["state"] in ("REJECTED",):
            return None
        if o.get("t_fill") is not None:
            return o["t_fill"] if o["t_fill"] <= until else None
        end = min(until, o.get("t_cxl") or until)
        t = self.tape.first_print(self.m, o["side"], o["price"], o["t_venue"], end)
        if t is not None:
            o["t_fill"] = t
        return t

    def poll(self, now):
        for o in self.orders:
            if o["state"] == "OPEN":
                if self._fill_time(o, now) is not None:
                    o["state"] = "FILLED"
                elif o.get("t_cxl") is not None and o["t_cxl"] <= now:
                    o["state"] = "CANCELLED"

    def inventory(self):
        inv = {s: {"qty": D(0), "cost": D(0)} for s in C.SIDES}
        for o in self.orders:
            if o["state"] == "FILLED":
                inv[o["side"]]["qty"] += o["qty"]
                inv[o["side"]]["cost"] += o["fill_px"] * o["qty"] + o.get("fee", D(0))
        return inv

    def resting(self, now):
        return [{"id": o["id"], "side": o["side"], "price": o["price"], "qty": o["qty"],
                 "age_s": max(0.0, now - o["t_dec"]), "reason": o["reason"], "cancel_pending": False}
                for o in self.orders if o["state"] == "OPEN"]

    def ledger_rows(self):
        return [{"side": o["side"], "price": str(o["price"]), "filled_qty": "0",
                 "venue_state": "ORDER_STATE_REJECTED", "venue_order_id": o["id"],
                 "created_at": dt.datetime.fromtimestamp(o["t_dec"], dt.timezone.utc).isoformat()}
                for o in self.orders if o["state"] == "REJECTED"]

    def step(self, now, book, p_up, ceiling):
        rep = {"t": round(now - self.ws, 2), "placed": [], "refused": [], "cancelled": []}
        self.poll(now)
        params = X.Btc5mExecutor.effective_params(_P(), ceiling)
        oo = X.open_offset_arm(self.m)
        if oo["mode"] == "ALTERNATE" and not oo["on"]:
            params = type(params)(**dict(vars(params), straddle_open_offset_ticks=0))
        params = C.with_completion_taker(C.with_ev_waiver(params))
        inv = self.inventory()
        dec = C.decide(book=book, t_in_window_s=now - self.ws, inventory=inv, resting=self.resting(now),
                       params=params, p_up=p_up, p_source=("VENUE_INDEX" if p_up is not None else None),
                       p_age_s=None, loss_room_usd=None)
        rep["action"], rep["why"] = dec["action"], dec["why"]
        todo = [o for o in dec["orders"] if isinstance(o, dict)]
        raced = False
        for op in (o for o in todo if o.get("op") == "CANCEL"):
            o = next((x for x in self.orders if x["id"] == op.get("id")), None)
            if o is None or o["state"] != "OPEN":
                continue
            tc = now + self.clat
            if self._fill_time(o, tc) is not None:
                o["state"] = "FILLED"
                raced = True
            else:
                o["t_cxl"], o["state"] = tc, "CANCELLED"
            rep["cancelled"].append(o["id"])
        for op in (o for o in todo if o.get("op") == "PLACE"):
            if raced:
                rep["refused"].append("DECISION_STALE_FILL_DURING_CANCEL")
                continue
            blk = X.open_after_reject_block(op, self.ledger_rows(), self.inventory(),
                                            dt.datetime.fromtimestamp(now, dt.timezone.utc),
                                            X.open_after_reject_guard_s())
            if blk is not None:
                rep["refused"].append(X.OPEN_AFTER_REJECT_REASON)
                continue
            taker = op.get("post_only") is not True
            if taker:
                if str(op.get("reason")) not in X.TAKER_COMPLETION_REASONS:
                    rep["refused"].append("TAKER_NEVER_SENT")
                    continue
                opp = C.DOWN if op["side"] == C.UP else C.UP
                held = [x for x in self.orders if x["state"] == "FILLED" and x["side"] == opp]
                basis = max((x["fill_px"] for x in held), default=None)
                working = sum((x["qty"] for x in self.orders if x["state"] == "OPEN" and x["side"] == op["side"]), D(0))
                o2 = dict(op, book=X.completion_book(op["side"], book))
                tf = X.completion_taker_fault(o2, sum((x["qty"] for x in held), D(0)), basis, working)
                if tf:
                    rep["refused"].append(tf)
                    continue
            else:
                _, g, _ = X.auth_post_only_guard(op, book)
                if g:
                    rep["refused"].append(g)
                    continue
            if any(x["state"] == "OPEN" and x.get("t_cxl") for x in self.orders):
                rep["refused"].append("CANCEL_PENDING")
                continue
            if sum(1 for x in self.orders if x["state"] == "OPEN") >= 2:
                rep["refused"].append("MAX_LIVE_ORDERS")
                continue
            if len(self.orders) >= 50:
                rep["refused"].append("WINDOW_ORDER_CAP")
                continue
            exp = C.exposure(self.inventory(), self.resting(now))
            notional = D(op["price"]) * D(op["qty"])
            if exp["total_exposure_usd"] + notional > params.max_exposure_usd:
                rep["refused"].append("BTC5M_EXPOSURE_CAP")
                continue
            o = {"id": "sim-%d" % (len(self.orders) + 1), "side": op["side"], "price": D(op["price"]),
                 "qty": D(op["qty"]), "reason": op.get("reason"), "t_dec": now, "t_venue": now + self.lat,
                 "taker": taker, "fill_px": D(op["price"])}
            vb = self.venue_book(o["t_venue"])
            if vb is None:
                o["state"] = "REJECTED"
            else:
                bid, ask = vb
                side_ask = ask if o["side"] == C.UP else round(1 - bid, 4)
                if taker:
                    if side_ask <= float(o["price"]) + EPS:
                        o["state"], o["t_fill"] = "FILLED", o["t_venue"]
                        o["fill_px"] = D(str(round(side_ask, 2)))
                        o["fee"] = fee_taker(o["fill_px"], o["qty"])
                    else:
                        o["state"] = "EXPIRED"       # IOC-like: nothing at the limit
                elif side_ask <= float(o["price"]) + EPS or self.tape.crossing_print(
                        self.m, o["side"], o["price"], o["t_venue"] - REJECT_PRINT_LOOKBACK_S, o["t_venue"]):
                    o["state"] = "REJECTED"
                else:
                    o["state"] = "OPEN"
            self.orders.append(o)
            rep["placed"].append((o["side"], str(o["price"]), str(o["qty"]), o["state"], o.get("reason")))
        self.log.append(rep)
        return rep

    def venue_book(self, t):
        r = self.tape.book(self.m, t)
        return None if r is None else (r[1], r[2])

    def close(self, t_end):
        self.poll(t_end)
        for o in self.orders:
            if o["state"] == "OPEN":
                o["t_cxl"] = t_end
                o["state"] = "FILLED" if self._fill_time(o, t_end) is not None else "CANCELLED"

    def pnl(self, up_won):
        inv = self.inventory()
        red = inv[C.UP]["qty"] if up_won else inv[C.DOWN]["qty"]
        return float(red - inv[C.UP]["cost"] - inv[C.DOWN]["cost"])


def book_of(bid, ask, age=D("0.05"), bid_sh=None, ask_sh=None):
    if bid is None or ask is None:
        return {"bid": None, "ask": None, "age_s": None, "bid_shares": None, "ask_shares": None,
                "price_source": None, "book_reason": "BOOK_UNUSABLE"}
    b, a = D(str(bid)).quantize(TICK), D(str(ask)).quantize(TICK)
    return {"bid": b, "ask": a, "age_s": age,
            "bid_shares": None if bid_sh is None else D(str(bid_sh)),
            "ask_shares": None if ask_sh is None else D(str(ask_sh)),
            "auth_bid": b, "auth_ask": a, "price_source": "AUTH_WS"}


def run_window(m, tape, fv, schedule, *, input_mode="TAPE", lat=0.45, book_shift=0.398):
    """schedule: [(t_in_window, usable, ceiling, logged_step_or_None)]"""
    ln = Lane(m, tape, fv, lat=lat, input_mode=input_mode)
    ws = ln.ws
    for i, (tw, usable, ceil, s) in enumerate(schedule):
        now = ws + tw
        lane_book = input_mode in ("INPUT", "BOOK_LANE") and s is not None
        lane_p = input_mode in ("INPUT", "P_LANE") and s is not None
        if lane_book:
            dd = s.get("depth_at_decision") or {}
            book = book_of(s.get("bid"), s.get("ask"), bid_sh=dd.get("bid_shares"), ask_sh=dd.get("ask_shares"))
        else:
            r = tape.book(m, now + book_shift)
            book = book_of(r[1], r[2], bid_sh=r[3], ask_sh=r[4]) if (r is not None and usable) else book_of(None, None)
        if lane_p:
            p = s.get("p_up")
        else:
            p = (fv.p_up(m, now) if i > 0 else (None, None))[0]
        ln.step(now, book, None if p is None else str(p), ceil)
    ln.close(ws + 300.0)
    return ln
