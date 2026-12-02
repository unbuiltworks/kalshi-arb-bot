"""Backtest of the sports quoting core with and without directional allocation.

READ-ONLY and offline. Replays RECORDED books (Polymarket US top-of-book,
with sizes where the recorder kept them, plus the international book for
the same game) through the PRODUCTION quoting function
`pmus_rn1_replica.quotes`, the production international guard rule
(an opening/extension bid must be at or under the international fair for
its side minus `guard_margin_ticks`), the production ladder rule (deeper
levels while the market's exact worst case stays inside the per-market
spend and unpaired caps), and -- for the directional policy --
`pmus_directional_alloc` on the same international fair band the engine
uses (mid and range over `fair_stable_s`, settled only when calm). There is
no second execution engine here: only the order book is simulated.

LABELS on every result:
  RECORDED   books, international quotes, settlement prices.
  MODELLED   fills: a resting maker bid at px fills when a later frame's
             ask for that side is at or below px ("touch", optimistic,
             queue-blind) or strictly below px ("through", strict: the level
             was traded through). Fill size is capped by the displayed ask
             size when the recording has sizes. New orders become active,
             and cancelled orders stop being fillable, only `latency_s`
             after the decision (the lane takes several round trips), so a
             price that runs over a stale bid fills it: that is the adverse
             selection the live markouts show.
  MODELLED   rewards: none (no reward programme is recorded for these
             markets). Reported as 0 and labelled; never confirmed income.
Every P&L here is THEORETICAL; none is realized.
"""
from __future__ import annotations

import gzip
import json
import os
from collections import defaultdict, deque
from decimal import ROUND_DOWN, Decimal as D
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional

from src import pmus_directional_alloc as DA
from src import pmus_rn1_replica as RN1

ONE, ZERO = D(1), D(0)

PRODUCTION_CFG: Dict[str, Any] = {
    "qty": "2", "depth_ticks": 1, "pair_cap": "0.97",
    "residual_cap_usd": "5", "per_market_usd": "12",
    "extend_max_up": "0.02", "refill_cooldown_s": 10.0,
    "px_min": "0.20", "px_max": "0.92", "fit_qty": True,
    "fit_pair_cap": True,
}

SIM_DEFAULTS: Dict[str, Any] = {
    "ladder_levels": 3, "ladder_step_ticks": 2,
    "guard_margin_ticks": 1, "intl_max_age_s": 20.0,
    "fair_stable_s": 10.0, "fair_max_range": "0.01",
    "latency_s": 3.0, "fill": "touch", "size_cap": True,
    "reprice_ticks": 1, "min_qty": "1",
    "fill_loss_touch": "0.089", "fill_loss_behind": "0.042",
    # production pauses (PMUS_TWO_SIDED_VOL_*, JUMP_*); pauses=False = none
    "pauses": False, "vol_window_s": 30.0, "vol_pause_usd": "0.03",
    "vol_calm_s": 60.0, "jump_ticks": 2, "jump_min_px": "0.02",
    "jump_pause_s": 15.0, "pause_extra_ticks": 1,
    # market slots (engine PMUS_TWO_SIDED_MAX_MARKETS / campaign cap);
    # None = every recorded market may quote at once (as before)
    "max_markets": None, "campaign_usd": None, "release_idle_s": 120.0,
    "release_balanced": False,
    # ECONOMIC SLOT ROTATION (engine PMUS_RN1_SLOT_ROTATE; default off):
    # with every slot held, at most every rot_select_s the flat holder with
    # the worst edge at its touch (international mid - touch - required
    # edge, best side) yields to the waiting market with the best one when
    # that is >= rot_min_edge and better by rot_margin, after rot_min_hold_s
    # in the slot; the holder's bids die after latency_s and the slot moves
    # only if it is then still flat; the released market cannot take a slot
    # for rot_backoff_s; one rotation per rot_gap_s.
    "econ_rotate": False, "rot_margin": "0.01", "rot_min_edge": "0",
    "rot_min_hold_s": 120.0, "rot_backoff_s": 600.0, "rot_gap_s": 60.0,
    "rot_select_s": 20.0, "rot_edge_max_age_s": 30.0,
    # the candidate's edge must have been >= rot_min_edge at every
    # selection pass for this long (a book that is merely stale for a few
    # seconds after a move is not an opportunity)
    "rot_persist_s": 0.0,
    # engine PMUS_RN1_OPEN_PACE_PER_MIN: new opening/extension orders per
    # rolling 60 s across all markets (None = unpaced)
    "open_pace_per_min": None,
    # time-weighted opportunity accounting (diagnostic only)
    "decompose": False, "dt_cap_s": 5.0,
    # FILL MODEL "queue" (29 Nov; ideas from hftbacktest's ProbQueueModel,
    # MIT, github.com/nkaz001/hftbacktest 5f3ec40, src/backtest/models/
    # queue.rs -- re-implemented here, the library is not a dependency):
    # an order joins BEHIND the size displayed at its price when it becomes
    # active (nothing ahead when it improves the touch); traded volume at
    # its level (queue_hit_frac of the recorded market volume while it is
    # at or ahead of the touch) and a share of displayed-size decreases
    # (the power-law probability the decrease was ahead of us) advance it;
    # it fills by the volume that trades beyond its queue position, or in
    # full when the level is traded through. A bid deeper than the
    # displayed levels can only fill once it is at the touch or through.
    "queue_hit_frac": 0.5, "queue_power": 3.0,
    # engine PMUS_RN1_KEEP_DEEPER_TICKS: an opening bid resting up to this
    # many ticks BELOW its target is kept (queue priority) -- 0 = off
    "keep_deeper_ticks": 0,
    # MISSING DATA NEVER GENERATES A FILL. A hole in a market's recording
    # longer than this voids its resting bids at the hole (Market.
    # _gap_guard). DEFAULT ON since 2026-11-29: before, an order placed
    # ahead of a hole "rested" through it and filled at the first frame
    # after, on prices nobody saw move (28 Nov has a 3 h 45 min hole,
    # 14:13-17:58Z; results published before this date were corrected).
    # The recorder samples every ~3 s; 60 s is 20 missed samples. None =
    # the old behaviour, for reproducing an uncorrected number only.
    "max_gap_s": 60.0,
    # scale allocator / shared risk (engine PMUS_RN1_SCALE; None = off):
    # {"slots": N, "stop": usd, "unpaired": usd, "alloc": bool,
    #  "sel_s": 20, "margin": 0.25, "fraction": 0.9, "armed_hold_s": 60}
    "scale": None,
    # ACTIVITY-AWARE SLOTS (engine PMUS_RN1_ACTIVITY_SELECT; None = off):
    # a market whose recorded book showed neither a traded-volume increase
    # nor a BBO change for activity_s may not TAKE a free slot, and a flat
    # holder with nothing filled-and-unpaired that is inactive that long
    # yields its slot when an active market is waiting (its bids die).
    "activity_s": None,
    # CAMPAIGN LOSS STOP counting resting bids (engine PILOT_LOSS_USD with
    # PMUS_RN1_LOSS_STOP_COUNTS_RESTING; None = off): settled results of
    # finished games + every open market's filled worst case (unpaired
    # worthless) - its resting bids' worst add (RN1.resting_loss_add); at
    # or below -stop no NEW bid (opening, extension or pairing) is placed.
    # Judged before the new bid (the engine includes it): looser by at most
    # one bid's worst add.
    "loss_stop_usd": None,
}


# ----------------------------------------------------------------- data
def load_cross_venue(paths: Iterable[str]) -> Dict[str, List[dict]]:
    """Frames per US slug from the two-venue recorder
    (analysis/l5/sports_wallets/cross_venue_sampler.py): each row has the
    international book of the FIRST outcome (ib/ia/ibq/iaq at ti) and the
    US book (ub/ua, ubq/uaq or ub3/ua3, state us, at tu)."""
    out: Dict[str, List[dict]] = defaultdict(list)
    for p in paths:
        op = gzip.open if p.endswith(".gz") else open
        with op(p, "rt") as fh:
            for line in fh:
                r = json.loads(line)
                if "games" in r or "slug" not in r:
                    continue
                if r.get("ub") is None or r.get("ua") is None:
                    continue
                fr = {
                    "t": float(r.get("tu") or r.get("ti")),
                    "yes_bid": D(str(r["ub"])), "yes_ask": D(str(r["ua"])),
                    "bid_q": r.get("ubq"), "ask_q": r.get("uaq"),
                    "state": r.get("us"),
                    "ib": None if r.get("ib") is None else D(str(r["ib"])),
                    "ia": None if r.get("ia") is None else D(str(r["ia"])),
                    "ti": r.get("ti")}
                # displayed levels and cumulative traded shares, when the
                # recorder kept them (fill model "queue")
                if r.get("ub3") is not None:
                    fr["bl"] = r["ub3"]
                if r.get("ua3") is not None:
                    fr["al"] = r["ua3"]
                if r.get("ush") is not None:
                    fr["vol"] = float(r["ush"])
                out["aec-" + r["slug"]].append(fr)
    for s in out:
        out[s].sort(key=lambda f: f["t"])
    return dict(out)


def align_intl(frames: List[dict]) -> Optional[bool]:
    """True if the international first outcome is the US YES side, False
    if it is the other side (flip), None if neither matches (drop)."""
    d_same, d_flip, n = 0.0, 0.0, 0
    for f in frames:
        if f["ib"] is None or f["ia"] is None:
            continue
        um = float(f["yes_bid"] + f["yes_ask"]) / 2
        im = float(f["ib"] + f["ia"]) / 2
        d_same += abs(um - im)
        d_flip += abs(um - (1 - im))
        n += 1
    if n < 10:
        return None
    a, b = d_same / n, d_flip / n
    if min(a, b) > 0.05:
        return None
    return a <= b


# ------------------------------------------------------------ simulator
class Market:
    def __init__(self, slug: str, tick: D, outcome_yes: Optional[int],
                 policy: Mapping[str, Any], sim: Mapping[str, Any]):
        self.slug, self.tick, self.outcome = slug, tick, outcome_yes
        self.policy, self.sim = dict(policy), dict(sim)
        self.pos = {"YES": ZERO, "NO": ZERO}
        self.cost = {"YES": ZERO, "NO": ZERO}
        self.last_fill_t: Dict[str, float] = {}
        self.orders: Dict[tuple, dict] = {}   # (side, level) -> order
        self.dying: List[dict] = []           # cancelled, still fillable
        self.fills: List[dict] = []
        self.fair_hist: deque = deque()
        self.favoured: Optional[str] = None
        self.spend = ZERO
        self.decisions = defaultdict(int)
        self.mid_hist: deque = deque()
        self.vol_until = 0.0
        self.jump_until = 0.0
        self.paused_s = 0.0
        self.last_t: Optional[float] = None
        self.fair_now: Optional[D] = None    # international YES fair
        self.vmid: deque = deque()           # (t, venue YES mid)
        self.tf_fh: deque = deque()          # (t, intl YES fair)
        self.band_now: Optional[dict] = None
        self.allow_new = True                # slot model (run())
        self.campaign_room: Optional[D] = None
        self.move_dir = 0                    # sign of the pausing move
        self.dec_t: Dict[str, float] = defaultdict(float)
        self.order_log: List[dict] = []       # ended orders (decompose)
        self.stale_fills = 0
        self.touch_edge: Optional[D] = None   # econ_rotate (run())
        self.touch_t = 0.0
        self.pace: Optional[list] = None      # shared opening pace (run())
        self._seen_t: Optional[float] = None  # last frame (gap guard)
        self.gaps: List[tuple] = []           # recording holes met
        self.risk: Any = None                 # shared risk / allocator
        self.start_t: Optional[float] = None  # kick-off (live_only etc.)
        self.last_want_t = 0.0
        self.scale_score: Optional[float] = None
        self.scale_t = 0.0
        self.cancels = 0

    # fair band exactly as Engine.intl_fair_band (on recorded samples)
    def band(self, t: float, mid: Optional[D]) -> Optional[dict]:
        if mid is None:
            self.fair_hist.clear()
            return None
        h = self.fair_hist
        h.append((t, mid))
        w = float(self.sim["fair_stable_s"])
        while len(h) > 1 and t - h[1][0] >= w:
            h.popleft()
        span = t - h[0][0]
        vals = [m for _t, m in h]
        lo, hi = min(vals), max(vals)
        settled = span >= w and (hi - lo) <= D(str(self.sim["fair_max_range"]))
        return {"mid": mid, "lo": lo, "hi": hi, "settled": settled}

    def _level_qty(self, f: dict, side: str, px: D) -> Optional[float]:
        """Displayed size resting at OUR price on OUR side (a NO bid at px
        is the YES ask level 1 - px); 0 when px improves the touch; None
        when the level is not among those recorded."""
        best = f["yes_bid"] if side == "YES" else ONE - f["yes_ask"]
        if px > best:
            return 0.0
        lv = f.get("bl") if side == "YES" else f.get("al")
        want = px if side == "YES" else ONE - px
        if lv:
            for p_, q_ in lv:
                if D(str(p_)) == want:
                    return float(q_)
            last = D(str(lv[-1][0]))
            inside = (want > last) if side == "YES" else (want < last)
            return 0.0 if inside else None      # a gap between levels
        if px == best:
            top = f.get("bid_q") if side == "YES" else f.get("ask_q")
            return None if top is None else float(top)
        return None

    def _queue_fill(self, o: dict, f: dict, t: float) -> D:
        """Contracts of `o` that fill on this frame under the queue model
        (see SIM_DEFAULTS)."""
        side, px = o["side"], o["px"]
        ask = f["yes_ask"] if side == "YES" else ONE - f["yes_bid"]
        best = f["yes_bid"] if side == "YES" else ONE - f["yes_ask"]
        vol = f.get("vol")
        pv = o.get("vol_prev")
        dv = 0.0 if vol is None or pv is None else max(0.0, vol - pv)
        o["vol_prev"] = vol if vol is not None else pv
        lvl = self._level_qty(f, side, px)
        if ask < px:
            return o["left"]                    # traded through
        if "front" not in o:
            o["front"] = lvl                    # None = not yet known
            o["front0"] = lvl
            o["lvl_prev"] = lvl
            return ZERO
        if o["front"] is None:
            o["front"], o["lvl_prev"] = lvl, lvl
            if lvl is not None and o.get("front0") is None:
                o["front0"] = lvl
            return ZERO
        front = float(o["front"])
        traded = dv * float(self.sim["queue_hit_frac"]) if px >= best \
            else 0.0
        front -= traded
        prev = o.get("lvl_prev")
        if lvl is not None and prev is not None and px <= best:
            chg = prev - lvl - traded
            if chg > 0:
                back = max(prev - max(front + traded, 0.0), 0.0)
                n_ = float(self.sim["queue_power"])
                fb, ff = back ** n_, max(front, 0.0) ** n_
                prob = 1.0 if fb + ff <= 0 else fb / (fb + ff)
                front = front - (1.0 - prob) * chg + \
                    min(back - prob * chg, 0.0)
            front = min(front, lvl)
        if px > best:
            front = min(front, 0.0)             # nothing rests ahead of us
        o["lvl_prev"] = lvl
        if front < 0 and traded > 0:
            got = min(float(o["left"]), -front)
            o["front"] = 0.0
            if self.policy.get("bb_simple"):
                # fractional sizing (engine PMUS_BEST_BID_ACQ_SIMPLE): the
                # venue fills in 0.01 steps
                return min(o["left"], D(repr(got)).quantize(
                    D("0.01"), rounding=ROUND_DOWN))
            q = D(int(got)) if got >= 1 else ZERO
            return q
        o["front"] = max(front, 0.0)
        return ZERO

    def _fill_one(self, o: dict, f: dict, t: float) -> None:
        side, px = o["side"], o["px"]
        through = self.sim["fill"] == "through"
        if side == "YES":
            ask, size = f["yes_ask"], f.get("ask_q")
        else:
            ask, size = ONE - f["yes_bid"], f.get("bid_q")
        if self.sim["fill"] == "queue":
            if o["left"] <= 0:
                return
            q = self._queue_fill(o, f, t)
            if q <= 0:
                return
        else:
            hit = ask < px if through else ask <= px
            if not hit or o["left"] <= 0:
                return
            q = o["left"]
            if self.sim["size_cap"] and size is not None:
                q = min(q, D(str(size)))
        if q <= 0:
            return
        o["left"] -= q
        o["filled"] = o.get("filled", ZERO) + q
        if o.get("dies_t") is not None:
            self.stale_fills += 1
        self.pos[side] += q
        self.cost[side] += px * q
        self.spend += px * q
        self.last_fill_t[side] = t
        vm = (f["yes_bid"] + f["yes_ask"]) / 2
        fz = self.fair_now
        self.fills.append({"t": t, "side": side, "px": px, "qty": q,
                           "role": o["role"], "level": o["level"],
                           "inside": bool(o.get("inside")),
                           "placed_t": o.get("placed_t"),
                           "stale": o.get("dies_t") is not None,
                           "fair_side": None if fz is None else
                           (fz if side == "YES" else ONE - fz),
                           "bbo_side_mid": vm if side == "YES" else ONE - vm})

    def _gap_guard(self, t: float) -> None:
        """MISSING DATA NEVER GENERATES A FILL (owner 2026-11-29). When the
        recording of this market has a hole longer than max_gap_s, every
        resting and dying order is voided AT the hole -- before the first
        frame after it can fill anything -- and every history that needs
        an unbroken series starts again. It lives here, in the only place
        a fill can be made, so no caller can bypass it."""
        gap = self.sim.get("max_gap_s")
        prev, self._seen_t = self._seen_t, t
        if not gap or prev is None or t - prev <= float(gap):
            return
        if self.orders or self.dying:
            self.decisions["gap_cancel"] += 1
            self.decisions["gap_voided_orders"] += \
                len(self.orders) + len(self.dying)
        self.orders.clear()
        self.dying = []
        self.fair_hist.clear()
        self.tf_fh.clear()
        self.mid_hist.clear()
        self.vmid.clear()
        self.gaps.append((prev, t))

    def fills_at(self, f: dict) -> None:
        t = f["t"]
        self._gap_guard(t)
        for o in list(self.orders.values()) + self.dying:
            if o["active_t"] <= t and (o.get("dies_t") is None or
                                       t < o["dies_t"]):
                self._fill_one(o, f, t)
        self.dying = [o for o in self.dying if t < o["dies_t"]]
        for k in [k for k, o in self.orders.items() if o["left"] <= 0]:
            self.orders[k]["end_t"] = t
            del self.orders[k]

    def _ladder(self, want: Mapping[str, Any]) -> list:
        lv = int(self.sim["ladder_levels"])
        if lv <= 1 and not any((getattr(self, "_extra", None) or {}
                                ).values()):
            return []
        t = self.tick
        step = int(self.sim["ladder_step_ticks"])
        planned = [(sd, tg["px"], tg["qty"], tg["role"] == "complete")
                   for sd, tg in want.items()
                   if sd in ("YES", "NO") and tg is not None]
        out: list = []
        cap_s = D(str(PRODUCTION_CFG["per_market_usd"]))
        cap_u = D(str(PRODUCTION_CFG["residual_cap_usd"]))
        mq = D(str(self.sim["min_qty"]))
        for side in ("YES", "NO"):
            tg = want.get(side)
            if tg is None:
                continue
            behind_c = tg["role"] == "complete"
            qty = D(str(PRODUCTION_CFG["qty"])) if behind_c else tg["qty"]
            role = "open" if behind_c else tg["role"]
            for k in range(1, lv + int((getattr(self, "_extra", None)
                                        or {}).get(side, 0))):
                px = tg["px"] - k * step * t
                if px < D(str(PRODUCTION_CFG["px_min"])) or px <= 0:
                    break

                def fits(qq: D) -> bool:
                    trial = planned + [(l_["side"], l_["px"], l_["qty"],
                                        False) for l_ in out] + \
                        [(side, px, qq, False)]
                    c = RN1.committed(self.pos, self.cost, trial,
                                      D(str(PRODUCTION_CFG["pair_cap"])))
                    return c["spend"] <= cap_s and c["unmatched"] <= cap_u
                lq = qty
                while lq - 1 >= mq and not fits(lq):
                    lq -= 1
                if lq < mq or not fits(lq):
                    continue
                out.append({"side": side, "px": px, "qty": lq,
                            "role": role, "level": k})
        return out

    def decide(self, f: dict, flip: bool) -> None:
        t = f["t"]
        tick = self.tick
        mid = None
        if f["ib"] is not None and f["ia"] is not None and \
                f["ia"] > f["ib"] and f.get("ti") is not None and \
                abs(t - float(f["ti"])) <= float(self.sim["intl_max_age_s"]):
            im = (f["ib"] + f["ia"]) / 2
            mid = (ONE - im) if flip else im
        band = self.band(t, mid)
        self.band_now = band
        self.fair_now = mid
        if self.policy.get("bb_acq_avgdown_edge") is not None:
            self.fair_age_now = None if mid is None else \
                abs(t - float(f["ti"]))
        dt = 0.0 if self.last_t is None else min(
            max(0.0, t - self.last_t), float(self.sim.get("dt_cap_s", 5.0)))
        ws = float(self.policy.get("weaken_s", 300))
        if mid is None:
            self.tf_fh.clear()
        else:
            self.tf_fh.append((t, mid))
            while len(self.tf_fh) > 1 and t - self.tf_fh[0][0] > ws:
                self.tf_fh.popleft()
        vm_now = (f["yes_bid"] + f["yes_ask"]) / 2
        self.vmid.append((t, vm_now))
        if self.policy.get("bb_acq_trend"):
            # engine Engine._bb_trend_note: (t, intl YES fair, venue mid)
            th = self.__dict__.setdefault("trend_h", deque())
            th.append((t, mid, vm_now))
            tc = self._bb_trend_cfg()
            while th and t - th[0][0] > max(float(tc["window_s"]),
                                            float(tc["stable_s"])) + 30.0:
                th.popleft()
            self.trend_now = t
        fw = float(self.policy.get("falling_s") or 0)
        while self.vmid and t - self.vmid[0][0] > max(fw, 1.0):
            self.vmid.popleft()
        pause_ticks = None
        if self.sim.get("pauses"):
            m_now = (f["yes_bid"] + f["yes_ask"]) / 2
            mh = self.mid_hist
            if mh:
                jump = abs(m_now - mh[-1][1])
                if jump >= tick * int(self.sim["jump_ticks"]) and \
                        jump >= D(str(self.sim["jump_min_px"])):
                    self.jump_until = t + float(self.sim["jump_pause_s"])
                    self.move_dir = 1 if m_now > mh[-1][1] else -1
            mh.append((t, m_now))
            while mh and t - mh[0][0] > float(self.sim["vol_window_s"]):
                mh.popleft()
            rng = max(m for _t, m in mh) - min(m for _t, m in mh)
            if rng >= D(str(self.sim["vol_pause_usd"])):
                self.vol_until = t + float(self.sim["vol_calm_s"])
                if m_now != mh[0][1]:
                    self.move_dir = 1 if m_now > mh[0][1] else -1
            if t < self.vol_until or t < self.jump_until:
                if self.last_t is not None:
                    self.paused_s += t - self.last_t
                tk = int((rng / tick).to_integral_value(
                    rounding="ROUND_CEILING"))
                pause_ticks = max(tk, int(self.sim["jump_ticks"])) + \
                    int(self.sim["pause_extra_ticks"])
        self.last_t = t
        self.touch_edge = None
        if f.get("state") not in (None, "MARKET_STATE_OPEN") or \
                f["yes_ask"] <= f["yes_bid"]:
            self._replace({}, t)
            self.decisions["not_open"] += 1
            return
        if self.policy.get("best_bid"):
            self._bb_reward_time(f, dt)
            sl_only = any(self.policy.get(k_) for k_ in (
                "bb_simple", "bb_acq_depth", "bb_acq_hedge_depth"))
            if (self.policy.get("bb_levels") or
                    self.policy.get("bb_progressive")) and not sl_only:
                # (the depth / simple profiles are single-level only, as
                # in the engine: they always take _best_bid)
                self._best_bid_ladder(f, t, tick, mid,
                                      pause_ticks is not None)
            else:
                self._best_bid(f, t, tick, mid, pause_ticks is not None)
            return
        if mid is not None:
            need0 = D(str(self.policy.get("ev_fill_loss", "0"))) + \
                D(str(self.policy.get("edge_min") or "0"))
            self.touch_edge = max(mid - f["yes_bid"],
                                  f["yes_ask"] - mid) - need0
            self.touch_t = t
        qc = dict(PRODUCTION_CFG)
        extra = {"YES": 0, "NO": 0}
        prob0 = None
        if self.policy.get("directional") and band and band["settled"]:
            prob0 = DA.probability(band["mid"], band["lo"], band["hi"],
                                   source="intl")
        if prob0 is not None:
            t0 = {"YES": f["yes_bid"], "NO": ONE - f["yes_ask"]}
            fl0 = {s_: D(str(self.policy.get("fill_loss_touch",
                                             self.sim["fill_loss_touch"])))
                   for s_ in ("YES", "NO")}
            qc["qty_side"] = DA.size_hint(
                prob=prob0, touch=t0, clip=qc["qty"], fill_loss=fl0,
                prev_favoured=self.favoured, cfg=self.policy.get("cfg"),
                max_qty=qc["qty"])
            extra = DA.ladder_hint(prob=prob0, touch=t0, fill_loss=fl0,
                                   prev_favoured=self.favoured,
                                   cfg=self.policy.get("cfg"))
            if self.policy.get("price_adds"):
                qc["adds_priced_externally"] = True
        self._extra = extra
        # sides the pausing move threatens (pause_side: only the side whose
        # price is FALLING can be run over; otherwise both, as before)
        p_sides = set()
        if pause_ticks is not None:
            if self.policy.get("pause_side") and self.move_dir:
                p_sides = {"YES"} if self.move_dir < 0 else {"NO"}
            else:
                p_sides = {"YES", "NO"}
        if p_sides and self.policy.get("pause_depth"):
            d0 = int(qc.get("depth_ticks", 1))
            qc["depth_ticks_side"] = {
                sd: (max(d0, pause_ticks) if sd in p_sides else d0)
                for sd in ("YES", "NO")}
            if p_sides == {"YES", "NO"}:
                qc["depth_ticks"] = max(d0, pause_ticks)
            if self.policy.get("pause_min_size"):
                qc["qty"] = str(self.sim["min_qty"])
            if self.policy.get("pause_completions_normal") and \
                    self.pos["YES"] != self.pos["NO"]:
                # engine default (PMUS_RN1_PAUSE_DEPTH_COMPLETIONS=0): the
                # completing side keeps its ordinary price and size
                cs_ = "YES" if self.pos["NO"] > self.pos["YES"] else "NO"
                os_ = "NO" if cs_ == "YES" else "YES"
                qc["depth_ticks_side"][cs_] = d0
                if self.policy.get("pause_min_size"):
                    qc["qty"] = PRODUCTION_CFG["qty"]
                    qc["qty_side"] = dict(qc.get("qty_side") or {},
                                          **{os_: str(self.sim["min_qty"])})
        hpc = self.policy.get("hedge_pair_cap")
        if hpc is not None and D(str(hpc)) < D(str(qc["pair_cap"])):
            qc["pair_cap"] = str(hpc)        # only ever tighter
        if self.policy.get("pair_reopen") is not None and \
                self.pos["YES"] == self.pos["NO"] and self.pos["YES"] > 0:
            # engine PMUS_RN1_PAIR_REOPEN: a locked pair re-opens without
            # the refill cooldown
            qc["refill_cooldown_s"] = float(self.policy["pair_reopen"])
        if self.policy.get("refill_cooldown_s") is not None:
            qc["refill_cooldown_s"] = float(self.policy["refill_cooldown_s"])
        self._score(f, tick, t)
        q = RN1.quotes(yes_bid=f["yes_bid"], yes_ask=f["yes_ask"], tick=tick,
                       pos=self.pos, cost=self.cost,
                       last_fill_t=self.last_fill_t, now=t,
                       min_qty=D(str(self.sim["min_qty"])),
                       c=qc)
        self._q0 = q
        pm = self.policy.get("price_mode")
        se = self.policy.get("size_edge")
        if (pm or se) and mid is not None:
            q = self._reprice(f, q, qc, tick, p_sides, t)
        want = {s: q.get(s) for s in ("YES", "NO")}
        self._why = {s_: (q.get("why_" + s_) or q.get("why"))
                     for s_ in ("YES", "NO") if want[s_] is None}
        ph_ = self.policy.get("phase")       # "live" | "pregame" | None
        if ph_ and self.start_t is not None and \
                (t >= self.start_t) != (ph_ == "live"):
            for s_ in ("YES", "NO"):
                if want[s_] is not None and want[s_]["role"] != "complete":
                    want[s_] = None
                    self.decisions["phase"] += 1
        if self.policy.get("inside") and pause_ticks is None:
            want = self._inside(f, want, tick)
        if p_sides and not self.policy.get("pause_depth"):
            for s_ in ("YES", "NO"):
                if s_ in p_sides and want[s_] is not None and \
                        want[s_]["role"] != "complete":
                    want[s_] = None
                    self._why[s_] = "paused"
                    self.decisions["paused"] += 1
        if not self.allow_new:
            for s_ in ("YES", "NO"):
                if want[s_] is not None and want[s_]["role"] != "complete":
                    want[s_] = None
                    self._why[s_] = "no_slot"
                    self.decisions["no_slot"] += 1
        # production international guard (opening/extension only)
        margin = tick * int(self.sim["guard_margin_ticks"])
        for s in ("YES", "NO"):
            tg = want[s]
            if tg is None or tg["role"] == "complete":
                continue
            if mid is None:
                continue                 # guard not requiring: no change
            fair_s = mid if s == "YES" else ONE - mid
            if tg["px"] > fair_s - margin:
                want[s] = None
                self._why[s] = "guard"
                self.decisions["guard"] += 1
        # hedge economics (offline knobs; completions only):
        #   hedge_give  complete only while px <= fair_side + give (the
        #               hedge's EV cost vs the independent fair is bounded;
        #               otherwise the favourable residual is held)
        #   hedge_frac  complete this fraction of the imbalance per order
        hg = self.policy.get("hedge_give")
        hf = self.policy.get("hedge_frac")
        for s in ("YES", "NO"):
            tg = want[s]
            if tg is None or tg["role"] != "complete":
                continue
            if hg is not None and mid is not None:
                fair_s = mid if s == "YES" else ONE - mid
                capx = fair_s + D(str(hg))
                if tg["px"] > capx:
                    if self.policy.get("hedge_mode") == "reprice":
                        capx = (capx / tick).to_integral_value(
                            rounding="ROUND_FLOOR") * tick
                        if capx > 0:
                            want[s] = dict(tg, px=capx)
                            self.decisions["hedge_repriced"] += 1
                            tg = want[s]
                        else:
                            want[s] = None
                            continue
                    else:
                        want[s] = None
                        self.decisions["hedge_held"] += 1
                        continue
            if hf is not None:
                o = "NO" if s == "YES" else "YES"
                need = self.pos[o] - self.pos[s]
                qq = max(D(str(self.sim["min_qty"])),
                         (need * D(str(hf))).to_integral_value(
                             rounding="ROUND_CEILING"))
                want[s] = dict(tg, qty=min(D(str(tg["qty"])), qq))
        # trading-first admission (pre-reward marginal EV; offline knobs):
        #   require_fair  no independent fair -> no opening/addition
        #   edge_min      fair_side - px - ev_fill_loss >= edge_min
        #   fav_side      "favorite" | "underdog": side by INTERNATIONAL fair
        #   falling_s/_ticks  no opening/addition on a side whose venue mid
        #                 fell by >= ticks over the last falling_s seconds
        for s in ("YES", "NO"):
            tg = want[s]
            if tg is None or tg["role"] == "complete":
                continue
            why = self._tf_why(s, tg["px"], mid, vm_now, tick,
                               tg.get("qty", 0))
            if why:
                want[s] = None
                self._why[s] = why
                self.decisions[why] += 1
        if self.policy.get("inside"):
            want = self._inside_pair_cap(want)
        prob = None
        if self.policy.get("directional") and band and band["settled"]:
            prob = DA.probability(band["mid"], band["lo"], band["hi"],
                                  source="intl")
        touch = {"YES": f["yes_bid"], "NO": ONE - f["yes_ask"]}
        fl = {}
        for s in ("YES", "NO"):
            tg = want.get(s)
            at = tg is not None and tg["px"] >= touch[s]
            key = "fill_loss_touch" if at else "fill_loss_behind"
            fl[s] = D(str(self.policy.get(key, self.sim[key])))
        if self.policy.get("directional"):
            res = DA.allocate(prob=prob, want=want, pos=self.pos, tick=tick,
                              min_qty=D(str(self.sim["min_qty"])),
                              touch=touch, fill_loss=fl,
                              prev_favoured=self.favoured,
                              cfg=self.policy.get("cfg"))
            rec = res.get("directional") or {}
            if rec.get("favoured"):
                self.favoured = rec["favoured"]
            for s in ("YES", "NO"):
                if want.get(s) is not None and res.get(s) is None:
                    self.decisions["directional_refused"] += 1
                want[s] = res.get(s) if want.get(s) is not None else None
        ladder = self._ladder(want)
        kept = []
        lq = {sd: (D(str(want[sd]["qty"])) if want.get(sd) is not None and
                   want[sd]["role"] != "complete" else ZERO)
              for sd in ("YES", "NO")}
        for l_ in ladder:
            if l_["role"] != "complete":
                lq[l_["side"]] += D(str(l_["qty"]))
            why = None if l_["role"] == "complete" else \
                self._tf_why(l_["side"], l_["px"], mid, vm_now, tick,
                             lq[l_["side"]])
            if why:
                self.decisions[why] += 1
            else:
                kept.append(l_)
        ladder = kept
        if self.policy.get("directional") and prob is not None and ladder:
            fl_b = {s: D(str(self.policy.get("fill_loss_behind",
                                              self.sim["fill_loss_behind"])))
                    for s in ("YES", "NO")}
            ladder, _ref = DA.allocate_ladder(
                prob=prob, ladder=ladder, front=want, pos=self.pos,
                min_qty=D(str(self.sim["min_qty"])), fill_loss=fl_b,
                cfg=self.policy.get("cfg"))
        targets = {}
        for s in ("YES", "NO"):
            if want.get(s) is not None:
                targets[(s, 0)] = dict(want[s], side=s, level=0)
        for l_ in ladder:
            targets[(l_["side"], l_["level"])] = dict(l_)
        lem = self.policy.get("ladder_edge_min")
        if lem is not None:
            for k_ in [k_ for k_ in targets if k_[1] > 0 and
                       targets[k_].get("role") != "complete"]:
                fc = self._fair_side(k_[0])
                if fc is None or fc - D(str(targets[k_]["px"])) < D(str(lem)):
                    del targets[k_]
                    self.decisions["ladder_edge"] += 1
        if self.campaign_room is not None:
            room = self.campaign_room
            for k_ in sorted(targets, key=lambda k: (k[1], k[0])):
                tg = targets[k_]
                if tg.get("role") == "complete":
                    continue
                c_ = D(str(tg["px"])) * D(str(tg["qty"]))
                if c_ > room:
                    del targets[k_]
                    self.decisions["campaign_cap"] += 1
                else:
                    room -= c_
        kt = self.policy.get("keep_tol")
        if kt is not None and self.allow_new:
            # QUEUE-PRIORITY HOLD (offline lever; NOT in the engine): an
            # opening bid already resting whose target has just vanished
            # is kept, at its own price, for at most keep_hold_s while it
            # still has (required edge - keep_tol) against the CURRENT
            # conservative fair, is not on a paused side, passes the
            # international guard and is not above its touch. It relaxes
            # the admission edge for a resting bid by keep_tol.
            hold = float(self.policy.get("keep_hold_s", 30.0))
            for (sd, lv), o in list(self.orders.items()):
                if lv != 0 or o["role"] == "complete" or \
                        (sd, 0) in targets or sd in p_sides:
                    o.pop("hold_t", None) if (sd, 0) in targets else None
                    continue
                fc = self._fair_side(sd, conservative=True)
                tch = f["yes_bid"] if sd == "YES" else ONE - f["yes_ask"]
                h0 = o.setdefault("hold_t", t)
                if fc is None or mid is None or t - h0 > hold or \
                        o["px"] > tch or \
                        fc - o["px"] < self._tf_need(sd, o["left"]) - \
                        D(str(kt)) or \
                        o["px"] > (mid if sd == "YES" else ONE - mid) - \
                        margin:
                    continue
                targets[(sd, 0)] = {"side": sd, "px": o["px"],
                                    "qty": o["left"], "role": o["role"],
                                    "level": 0}
                self.decisions["kept_hold"] += 1
        if self.policy.get("retain") and self.allow_new:
            # PMUS_RN1_RETAIN (engine, #251): a resting opening bid valid AT
            # ITS OWN PRICE (conservative fair - px >= need at its size, not
            # crossing, within retain_compete ticks of its touch, side not
            # paused) is kept unless the new target is cheaper by more than
            # retain_gain_usd over its remaining size, or the side was
            # refused for a non-economic reason.
            gain = D(str(self.policy.get("retain_gain_usd", "0.02")))
            comp = tick * int(self.policy.get("retain_compete", 3))
            for (sd, lv), o in list(self.orders.items()):
                if o["role"] == "complete" or sd in p_sides:
                    continue
                tg = targets.get((sd, lv))
                if tg is not None and (tg.get("role") == "complete" or
                                       abs(tg["px"] - o["px"]) < self.tick
                                       * int(self.sim["reprice_ticks"])):
                    continue
                if tg is None and not str((getattr(self, "_why", None) or
                                           {}).get(sd) or "").startswith(
                                               "tf_negative"):
                    continue
                if tg is not None and (o["left"] > D(str(tg["qty"])) or
                                       (o["px"] - tg["px"]) * o["left"] >
                                       gain):
                    continue
                fc = self._fair_side(sd, conservative=True)
                tch = f["yes_bid"] if sd == "YES" else ONE - f["yes_ask"]
                crs = f["yes_ask"] if sd == "YES" else ONE - f["yes_bid"]
                if fc is None or mid is None or o["px"] >= crs or \
                        tch - o["px"] > comp or \
                        fc - o["px"] < self._tf_need(sd, o["left"]) or \
                        o["px"] > (mid if sd == "YES" else ONE - mid) - \
                        margin:
                    continue
                targets[(sd, lv)] = {"side": sd, "px": o["px"],
                                     "qty": o["left"], "role": o["role"],
                                     "level": lv}
                self.decisions["retained"] += 1
        if self.sim.get("decompose"):
            self._decompose(f, tick, dt, pause_ticks is not None, p_sides,
                            targets)
        if self.risk is not None:
            targets = self.risk.filter(self, targets, t)
        self._replace(targets, t)

    # ------------------------------------------------ PMUS_BEST_BID_MODE
    def _stop_refuses(self, s: str, px: D, q: D, targets: Mapping) -> bool:
        """Engine final_gate campaign stop counting resting bids, WITH the
        new bid: refused when the campaign worst case (settled results +
        filled worst + resting worst, set by run() as stop_room = worst +
        stop) minus this bid's worst add is <= 0. No stop -> False."""
        room = getattr(self, "stop_room", None)
        if room is None:
            return False
        legs = [(tg["side"], tg["px"], D(str(tg["qty"])))
                for tg in targets.values()]
        add = RN1.resting_loss_add(self.pos, legs + [(s, px, q)]) - \
            RN1.resting_loss_add(self.pos, legs)
        if room - add <= 0:
            self.decisions["bb_refused:loss_stop"] += 1
            return True
        return False

    def _measure(self, f: dict, dt: float) -> None:
        """MEASUREMENT ONLY (sim "measure"): resting contract-seconds (at
        the touch / below it) and THEORETICAL reward qualification of the
        resting orders against the market's liquidity programme (sim
        "programs": {slug: build_program_map row}) with
        src.pmus_sports_rewards.resting_qualification on the recorded
        book (our orders added, not in it). Changes nothing."""
        if dt <= 0 or not self.orders:
            return
        mm = self.__dict__.setdefault("meas", defaultdict(float))
        touch = {"YES": f["yes_bid"], "NO": ONE - f["yes_ask"]}
        own = {"YES": [], "NO": []}
        for o in self.orders.values():
            q = float(o["left"])
            if q <= 0:
                continue
            mm["rest_cs"] += q * dt
            mm["touch_cs" if o["px"] >= touch[o["side"]] else
               "below_cs"] += q * dt
            own[o["side"]].append((float(o["px"]), q))
        prog = (self.sim.get("programs") or {}).get(self.slug)
        if not prog:
            return
        from src import pmus_sports_rewards as RW
        per = RW.paying_period(prog, now=f["t"])
        if per is None:
            mm["prog_not_paying_cs"] += sum(q for _p, q in own["YES"] +
                                            own["NO"]) * dt
            return
        bl = f.get("bl") or [(f["yes_bid"], f.get("bid_q") or 0)]
        al = f.get("al") or [(f["yes_ask"], f.get("ask_q") or 0)]
        book = {"bids": [{"px": float(p_), "qty": float(q_)} for p_, q_ in bl],
                "offers": [{"px": float(p_), "qty": float(q_)}
                           for p_, q_ in al]}
        rq = RW.resting_qualification(book, per, [], [], float(self.tick),
                                      add_yes=own["YES"], add_no=own["NO"])
        mm["prog_paying_cs"] += sum(q for _p, q in own["YES"] +
                                    own["NO"]) * dt
        mm["qual_cs"] += float(rq["qualifying_qty"]) * dt
        mm["theo_usd"] += float(rq["rate_usd_s"]) * dt

    def _bb_reward_time(self, f: dict, dt: float) -> None:
        """THEORETICAL qualifying time: resting contract-seconds within
        bb_reward_band of the venue mid (no reward dollars: none are
        verified)."""
        if self.sim.get("measure"):
            self._measure(f, dt)
        band = D(str(self.policy.get("bb_reward_band", "0.03")))
        vm = (f["yes_bid"] + f["yes_ask"]) / 2
        q = ZERO
        for o in self.orders.values():
            m_ = vm if o["side"] == "YES" else ONE - vm
            if m_ - o["px"] <= band:
                q += o["left"]
        self.decisions["bb_qual_contract_s"] += int(float(q) * dt)

    def _bb_simple(self) -> bool:
        """Engine PMUS_BEST_BID_ACQ_SIMPLE (policy bb_simple; favorite
        mode, single-level path only)."""
        return bool(self.policy.get("bb_simple")) and \
            DA.acq_mode(self.policy.get("bb_acq")) == "favorite"

    def _bb_unp(self, s: str) -> D:
        o_ = "NO" if s == "YES" else "YES"
        u = max(ZERO, self.pos[o_] - self.pos[s])
        if self._bb_simple():
            return u.quantize(D("0.01"), rounding=ROUND_DOWN)
        return u.to_integral_value(rounding="ROUND_FLOOR")

    def _bb_unp_min(self) -> D:
        return D("0.01") if self._bb_simple() else ONE

    def _bb_pcap(self) -> D:
        cap = D(str(self.policy.get("bb_pair_cap", "0.97")))
        if self._bb_simple():
            return min(cap, D(str(self.policy.get("bb_acq_pair_cap", cap))))
        return cap

    def _bb_pairing(self, s: str, px: D, cr: D) -> bool:
        """Engine PMUS_BEST_BID_PAIR_ADMIT (policy bb_pair_admit)."""
        if not self.policy.get("bb_pair_admit") or \
                self._bb_unp(s) < self._bb_unp_min():
            return False
        o_ = "NO" if s == "YES" else "YES"
        ok = D(str(PRODUCTION_CFG["px_min"])) <= px <= \
            D(str(PRODUCTION_CFG["px_max"])) and ZERO < px < cr and \
            px + self.cost[o_] / self.pos[o_] <= self._bb_pcap()
        if ok and self._bb_simple() and self.policy.get("bb_acq_trend") \
                and self.policy.get("bb_acq_trend_hedge"):
            # engine _bb_trend_hold_sides / _bb_trend_defers
            fc = self._fair_side(o_, conservative=True)
            ts = self._bb_trend(o_)
            hold_e = D(str(self.policy.get("bb_acq_trend_hold_edge", "0")))
            if fc is not None and fc - self.cost[o_] / self.pos[o_] >= \
                    hold_e and ts["state"] != "unknown" and \
                    not ts["block"] and not self._bb_admit(s, px):
                self.decisions["bb_acq_trend_hold"] += 1
                return False
        return ok

    def _best_bid_ladder(self, f: dict, t: float, tick: D,
                         mid: Optional[D], paused: bool) -> None:
        """Engine _rn1_best_bid_ladder on a recorded frame."""
        prog = bool(self.policy.get("bb_progressive"))
        levels = (2,) if prog else tuple(self.policy["bb_levels"])
        touch = {"YES": f["yes_bid"], "NO": ONE - f["yes_ask"]}
        cross = {"YES": f["yes_ask"], "NO": ONE - f["yes_bid"]}
        margin = tick * int(self.sim["guard_margin_ticks"])
        cap_s = D(str(self.policy.get("bb_per_market_usd", "12")))
        cap_u = D(str(self.policy.get("bb_unpaired_usd", "10")))
        qmax = min(int(self.policy.get("bb_qty", 2)),
                   int(self.policy.get("bb_max_qty", 2)))
        pmin = D(str(PRODUCTION_CFG["px_min"]))
        pmax = D(str(PRODUCTION_CFG["px_max"]))

        def ok(s_, px, cr=ONE + ONE):
            return pmin <= px <= pmax and ZERO < px < cr and \
                self._bb_admit(s_, px)
        targets: Dict[tuple, dict] = {}
        self._why = {}
        planned: list = []

        def _saf(s_):
            if mid is None or self._fair_side(s_, True) is None:
                return "no_fair"
            if touch[s_] > (mid if s_ == "YES" else ONE - mid) - margin:
                return "guard"
            return None if self.allow_new else "no_slot"
        pairing = {s_ for s_ in ("YES", "NO")
                   if (_saf(s_) in ("no_fair", "guard") or (
                       _saf(s_) is None and not ok(s_, touch[s_],
                                                   cross[s_])))
                   and self._bb_pairing(s_, touch[s_], cross[s_])}
        acq = self._bb_acquisition(touch, cross, pairing, _saf)
        acq_on = DA.acq_mode(self.policy.get("bb_acq")) is not None
        for s in sorted(("YES", "NO"), key=lambda s_: s_ not in pairing):
            safety = None if s in pairing else _saf(s)
            mine = sorted(((k, o) for k, o in self.orders.items()
                           if k[0] == s), key=lambda it: -it[1]["px"])
            kept_px, used = [], set()
            step_to = None
            for k, o in mine:
                why = None
                if safety:
                    why = "safety:" + safety
                elif s in acq:
                    why = "acquisition:" + acq[s]
                elif len(kept_px) >= len(levels):
                    why = "level_excess"
                elif s in pairing and (kept_px or D(str(o["left"])) >
                                       self._bb_unp(s)):
                    why = "economic:pairing_excess"
                elif not ok(s, o["px"]) and not (
                        s in pairing and self._bb_pairing(s, o["px"], ONE)):
                    why = "economic:admission_fails"
                elif prog and not paused and o["px"] + tick <= touch[s] \
                        and ok(s, o["px"] + tick, cross[s]):
                    why = "economic:progressive_step"
                    step_to = o["px"] + tick
                if why:
                    self.decisions["bb_cancel:" + why] += 1
                    continue
                kept_px.append(o["px"])
                used.add(k[1])
                targets[k] = {"side": s, "px": o["px"], "qty": o["left"],
                              "role": o["role"], "level": k[1]}
                planned.append((s, o["px"], o["left"], False))
            if safety or paused:
                self.decisions["bb_refused:" + (safety or "pause")] += 1
                continue
            if s in acq:
                self.decisions["bb_refused:acq"] += 1
                continue
            free = len(levels) - len(kept_px)
            cands = [step_to] if step_to is not None else \
                [touch[s] - k_ * tick for k_ in levels]
            o_ = "NO" if s == "YES" else "YES"
            slot = 0
            if s in pairing:
                cands = [touch[s]]
                free = min(free, 1 - len(kept_px))
            for px in cands:
                if free <= 0:
                    break
                if px in kept_px or not (
                        self._bb_pairing(s, px, cross[s]) if s in pairing
                        else ok(s, px, cross[s])):
                    continue
                partners = [p_ for s_, p_, _q, _c in planned if s_ == o_]
                if self.pos[o_] > self.pos[s]:
                    partners.append(self.cost[o_] / self.pos[o_])
                if partners and px + max(partners) > \
                        D(str(self.policy.get("bb_pair_cap", "0.97"))):
                    self.decisions["bb_pair_cap"] += 1
                    continue
                q = D(qmax)
                while q >= 1:
                    c = RN1.committed(self.pos, self.cost,
                                      planned + [(s, px, q, False)])
                    if c["spend"] <= cap_s and c["unmatched"] <= cap_u:
                        break
                    q -= 1
                if s in pairing:
                    q = min(q, self._bb_unp(s))
                elif acq_on:
                    q = min(q, D(int(self.policy.get("bb_acq_clip", 1))))
                if q < 1:
                    self.decisions["bb_market_caps"] += 1
                    continue
                if self._stop_refuses(s, px, q, targets):
                    continue
                while slot in used:
                    slot += 1
                used.add(slot)
                targets[(s, slot)] = {"side": s, "px": px, "qty": q,
                                      "role": "extend" if self.pos[s] >
                                      self.pos[o_] else "open",
                                      "level": slot}
                planned.append((s, px, q, False))
                free -= 1
        if self.policy.get("bb_brain_act"):
            self._bb_brain_act(targets, planned, touch, tick, cap_s, cap_u)
        if self.campaign_room is not None:
            room = self.campaign_room
            for k_ in sorted(targets, key=lambda k: (k not in self.orders,
                                                     k)):
                c_ = D(str(targets[k_]["px"])) * D(str(targets[k_]["qty"]))
                if k_ not in self.orders and c_ > room:
                    del targets[k_]
                    self.decisions["campaign_cap"] += 1
                else:
                    room -= c_
        if self.risk is not None:
            targets = self.risk.filter(self, targets, t)
        self._replace(targets, t)

    def _bb_brain_act(self, targets: Dict[tuple, dict], planned: list,
                      touch: Mapping[str, D], tick: D, cap_s: D,
                      cap_u: D) -> None:
        """Engine l5_brain_act (PMUS_L5_BRAIN_ACT) on a recorded frame: the
        same pure chooser over sub-plans of the NEW admitted levels. Policy:
        bb_brain_as {sport: USD} (measured adverse selection, else
        bb_as_usd), bb_brain_fill_per_h, bb_brain_fill_decay,
        bb_brain_horizon_h, bb_brain_risk_per_usd, bb_brain_req_cost_usd.
        Reward 0 (none calibrated). SIMULATED."""
        from src import pmus_rn1_adaptive_size as AS
        pol = self.policy
        newk = [k for k in targets if k not in self.orders]
        if not newk:
            return
        adm = [(targets[k]["side"], targets[k]["px"], targets[k]["qty"])
               for k in newk]
        sport = self.slug.split("-")[1] if self.slug.count("-") else ""
        prior = D(str(pol.get("bb_as_usd", "0.01")))
        as_usd = D(str((pol.get("bb_brain_as") or {}).get(sport, prior)))
        upv = pol.get("bb_brain_unpaired_value")
        if isinstance(upv, dict):
            # by sport (the engine's learned store), else all sports
            upv = upv.get(sport, upv.get("*"))
        # the pairing bids the engine admitted: never judged by the policy
        # overlay, and without a valid value of an unpaired contract
        # (operator or learned) not judged by the brain at all (engine
        # "pairing_passthrough:no_unpaired_value")
        ppk = set()
        for sd_ in ("YES", "NO"):
            pr_ = [D(str(p_)) for s_, p_, _q in adm if s_ == sd_ and
                   self._bb_pairing(s_, D(str(p_)), ONE)]
            if pr_:
                ppk.add((sd_, max(pr_)))
        if as_usd > prior:
            # PR #254 strategy_action "reduce" on learned negative
            # markouts: levels 1-3 only, one contract
            adm = [(s_, p_, q_) if (s_, D(str(p_))) in ppk else
                   (s_, p_, min(q_, ONE)) for s_, p_, q_ in adm
                   if p_ < touch[s_] or (s_, D(str(p_))) in ppk]
        if upv is None and ppk:
            adm = [a_ for a_ in adm if (a_[0], D(str(a_[1]))) not in ppk]
            self.decisions["brain_pair_passthrough"] += len(ppk)
        rate = float(pol.get("bb_brain_fill_per_h", 0.1)) * \
            float(pol.get("bb_brain_horizon_h", 3.0))
        decay = float(pol.get("bb_brain_fill_decay", 0.5))
        edge, fill, asx = {}, {}, {}
        for s_, p_, _q in adm:
            k = (s_, D(str(p_)))
            if self._bb_pairing(s_, D(str(p_)), ONE):
                # a pairing bid on its marginal portfolio value: the pair
                # it locks minus the value of holding (operator / learned)
                o_ = "NO" if s_ == "YES" else "YES"
                edge[k] = ONE - self.cost[o_] / self.pos[o_] - p_ - \
                    D(str(upv))
                asx[k] = ZERO
                fill[k] = min(1.0, rate * decay ** max(0, int(
                    (touch[s_] - p_) / tick)))
                continue
            edge[k] = self._fair_side(s_, conservative=True) - p_
            asx[k] = as_usd
            fill[k] = min(1.0, rate * decay ** max(0, int(
                (touch[s_] - p_) / tick)))
        base = [x for x in planned if not any(
            x[0] == a_[0] and x[1] == a_[1] for a_ in adm)]
        c0 = RN1.committed(self.pos, self.cost, base)
        rk = D(str(pol.get("bb_brain_risk_per_usd", "0")))

        def com(plan):
            return RN1.committed(self.pos, self.cost, base + [
                (s_, p_, q_, False) for s_, p_, q_ in plan])
        ctx = {"edge": edge, "as": asx, "fill": fill, "reward": None,
               "risk": lambda pl: rk * max(ZERO, com(pl)["unmatched"]
                                           - c0["unmatched"]),
               "req_cost_per_order": pol.get("bb_brain_req_cost_usd", "0")}
        dec = AS.choose_plan(
            AS.act_plans(adm), lambda pl: AS.act_evaluate(pl, ctx),
            lambda pl: com(pl)["spend"] <= cap_s and
            com(pl)["unmatched"] <= cap_u)
        plan = list(dec["plan"])
        if not AS.act_valid(plan, adm):
            plan = []
        keep = {(s_, D(str(p_))): q_ for s_, p_, q_ in plan}
        for k in newk:
            kk = (targets[k]["side"], D(str(targets[k]["px"])))
            if upv is None and kk in ppk:
                continue                         # passed through
            q_ = keep.get(kk)
            if q_ is None:
                del targets[k]
                self.decisions["brain_act_dropped"] += 1
            elif q_ != targets[k]["qty"]:
                targets[k]["qty"] = q_
                self.decisions["brain_act_shrunk"] += 1

    def _bb_acquisition(self, touch: Mapping[str, D], cross: Mapping[str, D],
                        pairing: set, saf: Any) -> Dict[str, str]:
        """Engine Engine._bb_acquisition (PMUS_BEST_BID_ACQ, policy bb_acq,
        bb_acq_hyst, bb_acq_clip): {side: why} refused new-exposure sides; a refused
        side whose admitted bid would pair held inventory joins `pairing`.
        Empty with bb_acq unset."""
        mode = DA.acq_mode(self.policy.get("bb_acq"))
        if mode is None:
            return {}
        b = self.band_now
        prob = None if not b or not b.get("settled") else \
            {"p": b["mid"], "lo": b["lo"], "hi": b["hi"]}
        pmin = D(str(PRODUCTION_CFG["px_min"]))
        pmax = D(str(PRODUCTION_CFG["px_max"]))
        out: Dict[str, str] = {}
        hyst = self.policy.get("bb_acq_hyst", "0.02")
        prev = getattr(self, "acq_fav", None)
        fav = DA.favorite_side(prob, prev, hyst)
        if fav is not None and fav != prev:
            self.acq_fav = fav
            self.decisions["bb_acq_favorite_set" if prev is None
                           else "bb_acq_favorite_flip"] += 1
        for s in ("YES", "NO"):
            if s in pairing:
                continue
            why = DA.acquisition_why(mode, s, self.pos, prob, hyst, prev)
            if why is None:
                continue
            px = touch[s]
            if saf(s) is None and pmin <= px <= pmax and px < cross[s] and \
                    self._bb_admit(s, px) and self._bb_pairing(s, px,
                                                               cross[s]):
                pairing.add(s)
                continue
            out[s] = why
            self.decisions["bb_acq:" + why] += 1
        return out

    def _bb_trend_cfg(self) -> Dict[str, Any]:
        """Engine BEST_BID_ACQ_TREND_CFG from policy bb_acq_trend_* keys."""
        pol = self.policy
        return {k: pol.get("bb_acq_trend_" + k, v)
                for k, v in DA.TREND_DEFAULTS.items()}

    def _bb_trend(self, s: str) -> Dict[str, Any]:
        return DA.trend_state(getattr(self, "trend_h", ()), s,
                              float(getattr(self, "trend_now", 0.0)),
                              self._bb_trend_cfg())

    def _bb_trend_net(self, s: str, px: D) -> Optional[D]:
        """Admission net minus min edge (engine _bb_trend_qty's excess)."""
        pol = self.policy
        me = D(str(pol.get("bb_acq_min_edge",
                           pol.get("bb_min_edge_usd", "0.01"))))
        if pol.get("bb_acq_fresh_fair"):
            fr = self._fair_side(s, conservative=False)
            return None if fr is None else fr - px - me
        fc = self._fair_side(s, conservative=True)
        return None if fc is None else \
            fc - px - D(str(pol.get("bb_as_usd", "0.01"))) - me

    def _bb_admit(self, s: str, px: D) -> bool:
        ok = self._bb_admit0(s, px)
        ad = self.policy.get("bb_acq_avgdown_edge")
        if ok and self._bb_simple() and ad is not None and \
                self.pos[s] > 0 and px < self.cost[s] / self.pos[s]:
            # engine _bb_avgdown_gate: fresh fair + extra allowance
            age = getattr(self, "fair_age_now", None)
            ex = self._bb_trend_net(s, px)
            if age is None or age > float(self.policy.get(
                    "bb_acq_avgdown_max_age_s", 5)) or ex is None or \
                    ex < D(str(ad)):
                self.decisions["bb_acq_avgdown_block"] += 1
                return False
        if ok and self._bb_simple() and self.policy.get("bb_acq_trend") \
                and self._bb_trend(s)["block"]:
            self.decisions["bb_acq_trend_block"] += 1
            return False
        return ok

    def _bb_admit0(self, s: str, px: D) -> bool:
        """engine Engine.best_bid_admit: conservative settled fair - px -
        maker fee (0 here) - AS allowance + confirmed reward (0) >= min.
        Simple profile (Engine.best_bid_admit_simple): the same with
        bb_acq_min_edge (default bb_min_edge_usd); with bb_acq_fresh_fair
        the settled band's FRESH fair (its mid) and no AS allowance."""
        fc = self._fair_side(s, conservative=True)
        if fc is None:
            return False
        pol = self.policy
        if self._bb_simple():
            me = D(str(pol.get("bb_acq_min_edge",
                               pol.get("bb_min_edge_usd", "0.01"))))
            if pol.get("bb_acq_fresh_fair"):
                fr = self._fair_side(s, conservative=False)
                return fr is not None and fr - px >= me
            return fc - px - D(str(pol.get("bb_as_usd", "0.01"))) >= me
        return fc - px - D(str(pol.get("bb_as_usd", "0.01"))) >= \
            D(str(pol.get("bb_min_edge_usd", "0.01")))

    def _bb_size(self, s: str, px: D, planned: list, pairing: set,
                 cap_s: D, cap_u: D, qmax: int, check_pair: bool = False,
                 want_qty: Optional[D] = None) -> D:
        """Engine best_bid_qty_frac (simple profile): the largest 0.01-step
        quantity <= min(want, qmax) inside the spend and unpaired caps
        (want = the unpaired quantity for a pairing bid, else the clip);
        0 below the venue minimum. check_pair: also the pair-cost
        pre-check (the reprice-up feasibility test)."""
        o_ = "NO" if s == "YES" else "YES"
        if check_pair:
            partners = [p_ for s_, p_, _q, _c in planned if s_ == o_]
            if self.pos[o_] > self.pos[s]:
                partners.append(self.cost[o_] / self.pos[o_])
            if partners and px + max(partners) > \
                    D(str(self.policy.get("bb_pair_cap", "0.97"))):
                return ZERO
        st = D("0.01")
        mq = max(st, D(str(self.sim.get("bb_min_qty", "0.01"))))
        usd = self.policy.get("bb_acq_clip_usd")
        if want_qty is not None:
            want = want_qty
        elif s in pairing:
            want = self._bb_unp(s)
        elif usd is not None:
            # notional clip (Engine._bb_clip_qty): floor(usd / px, 0.01)
            want = (D(str(usd)) / px).quantize(st, rounding=ROUND_DOWN)
            if want < mq:
                self.decisions["bb_notional_below_min"] += 1
                return ZERO
        else:
            want = D(str(self.policy.get("bb_acq_clip", 1)))
        top = min(want, D(qmax))
        hi = int((top / st).to_integral_value(rounding="ROUND_FLOOR"))
        lo = int((mq / st).to_integral_value(rounding="ROUND_CEILING"))

        def fits(n: int) -> bool:
            c = RN1.committed(self.pos, self.cost,
                              planned + [(s, px, n * st, False)])
            return c["spend"] <= cap_s and c["unmatched"] <= cap_u
        if hi < lo or not fits(lo):
            return ZERO
        while lo < hi:
            m_ = (lo + hi + 1) // 2
            if fits(m_):
                lo = m_
            else:
                hi = m_ - 1
        return lo * st

    def _bb_flip_keep(self, s: str) -> list:
        """Engine Engine._bb_flip_keep on the replay book: keys of the
        resting bids on the not-favoured side `s` kept as justified hedges
        (cheapest first: price + the other side's held average <= the pair
        cap, quantity within the remaining unpaired)."""
        o_ = "NO" if s == "YES" else "YES"
        room = self._bb_unp(s)
        if room <= 0:
            return []
        avg = self.cost[o_] / self.pos[o_]
        cap = self._bb_pcap()
        out = []
        for k, o in sorted(((k, o) for k, o in self.orders.items()
                            if k[0] == s and o["left"] > 0),
                           key=lambda it: (it[1]["px"], it[0])):
            if o["px"] + avg > cap or o["left"] > room:
                continue
            out.append(k)
            room -= o["left"]
        return out

    def _bb_ladder(self, s: str, touch: Mapping[str, D],
                   cross: Mapping[str, D], depth: Mapping[str, D], saf: Any,
                   targets: Dict[tuple, dict], no_new: bool, cap_s: D,
                   cap_u: D, qmax: int, mid: Optional[D], margin: D,
                   now: float = 0.0) -> None:
        """Engine Engine._bb_ladder_plan (policy bb_acq_ladder > 1, with
        bb_simple): up to N favoured bids at the anchor and N-1 ticks
        below; a filled level is topped up at the same tick (key (s,
        10000 + tick index)); re-centred when the adaptive price moves more
        than N-1 ticks or the favourite changes; deepest levels dropped
        first when a cap binds. Adds `targets` in place."""
        n = int(self.policy.get("bb_acq_ladder") or 1)
        t = self.tick
        pmin = D(str(PRODUCTION_CFG["px_min"]))
        pmax = D(str(PRODUCTION_CFG["px_max"]))
        if saf(s) is not None:
            self.decisions["bb_refused:" + saf(s)] += 1
            return
        pol = self.policy
        fs = None if mid is None else (mid if s == "YES" else ONE - mid)
        skip_nc = bool(pol.get("bb_acq_skip_not_cheap"))
        # engine _bb_ladder_target: highest admissible tick at or below
        # touch - offset (offset bb_acq_offset_ticks, scan bb_acq_depth_ticks)
        tp = None
        o_ = "NO" if s == "YES" else "YES"
        pc = [tg["px"] for tg in targets.values() if tg["side"] == o_]
        if self.pos[o_] > self.pos[s]:
            pc.append(self.cost[o_] / self.pos[o_])
        pcap = D(str(pol.get("bb_pair_cap", "0.97")))
        start = touch[s] - int(pol.get("bb_acq_offset_ticks") or 0) * t
        for k in range(0, int(pol.get("bb_acq_depth_ticks", 10)) + 1):
            px = start - k * t
            if px < pmin or px <= 0:
                break
            if px > pmax or px >= cross[s] or (pc and px + max(pc) > pcap) \
                    or not self._bb_admit(s, px):
                continue
            if not skip_nc and (fs is None or px > fs - margin):
                continue
            tp = px
            break
        st = getattr(self, "lad", None)
        anchor = st[1] if st and st[0] == s else None
        held = self.pos[s]
        if pol.get("bb_acq_recentre") == "fill":
            move = anchor is None or (st[2] is not None and held > st[2])
        else:
            move = anchor is None or (tp is not None and
                                      abs(tp - anchor) > (n - 1) * t)
        if move and tp is not None:
            if anchor is not None and tp != anchor:
                self.decisions["bb_ladder_recentre"] += 1
            anchor = tp
        self.lad = (s, anchor, held)
        if anchor is None:
            return
        cool = float(pol.get("bb_acq_cooldown_s") or 0)
        lf = self.last_fill_t.get(s)
        if cool > 0 and lf is not None and now - lf < cool:
            no_new = True
        o_ = "NO" if s == "YES" else "YES"
        mine: Dict[D, list] = {}
        for k, o in self.orders.items():
            if k[0] == s and o["left"] > 0:
                mine.setdefault(o["px"], []).append((k, o))
        partners = [tg["px"] for tg in targets.values() if tg["side"] == o_]
        if self.pos[o_] > self.pos[s]:
            partners.append(self.cost[o_] / self.pos[o_])
        plan = [(tg["side"], tg["px"], D(str(tg["qty"])), False)
                for tg in targets.values()]
        mq = max(D("0.01"), D(str(self.sim.get("bb_min_qty", "0.01"))))
        usd = self.policy.get("bb_acq_clip_usd")

        def fits(legs):
            c = RN1.committed(self.pos, self.cost, legs)
            return c["spend"] <= cap_s and c["unmatched"] <= cap_u
        stop = False
        n_lv = n
        bl = pol.get("bb_acq_trend_base_levels")
        if pol.get("bb_acq_trend") and bl and not self._bb_trend(s)["deep"]:
            n_lv = max(1, min(n, int(bl)))   # engine _bb_trend_levels
        for i in range(n_lv):
            px = anchor - i * t
            rest = mine.pop(px, [])
            bad = stop or not (pmin <= px <= pmax) or px <= 0 or \
                px >= cross[s] or not self._bb_admit(s, px) or (
                    not skip_nc and px > touch[s] and
                    (fs is None or px > fs - margin)) or (
                    partners and px + max(partners) >
                    D(str(self.policy.get("bb_pair_cap", "0.97"))))
            if not bad and rest:
                trial = plan + [(s, px, o["left"], False) for _k, o in rest]
                if fits(trial):
                    plan = trial
                else:
                    stop = bad = True
                    self.decisions["bb_cancel:acq_ladder:cap_drop_deepest"] \
                        += len(rest)
            if bad:
                continue                   # its resting orders die
            for k, o in rest:
                targets[k] = {"side": s, "px": o["px"], "qty": o["left"],
                              "role": o["role"], "level": k[1]}
            if no_new:
                continue
            cq = (D(str(usd)) / px).quantize(D("0.01"), rounding=ROUND_DOWN) \
                if usd is not None else \
                D(str(self.policy.get("bb_acq_clip", 1)))
            fe = pol.get("bb_acq_trend_full_edge")
            if pol.get("bb_acq_trend") and fe is not None and cq >= mq:
                ex = self._bb_trend_net(s, px)  # engine _bb_trend_qty
                if ex is not None:
                    cq = DA.edge_scaled_qty(cq, ex, fe, mq)
            miss = cq - sum((o["left"] for _k, o in rest), ZERO)
            if cq < mq or miss < mq:
                continue
            add = self._bb_size(s, px, plan, set(), cap_s, cap_u, qmax,
                                want_qty=miss)
            if add <= 0:
                stop = True
                continue
            if self._stop_refuses(s, px, add, targets):
                stop = True
                continue
            idx = int((px / t).to_integral_value())
            key = (s, idx)
            while key in self.orders or key in targets:
                key = (s, key[1] + 10000)
            targets[key] = {"side": s, "px": px, "qty": add,
                            "role": "extend" if self.pos[s] > self.pos[o_]
                            else "open", "level": key[1]}
            plan.append((s, px, add, False))

    def _bb_acq_depth(self, touch: Mapping[str, D], cross: Mapping[str, D],
                      pairing: set, acq: Dict[str, str], saf: Any,
                      mid: Optional[D], margin: D) -> Dict[str, D]:
        """Engine Engine._bb_acq_depth (policy bb_acq_depth /
        bb_acq_hedge_depth / bb_acq_depth_ticks; both implied by
        bb_simple): {side: price} below a refused touch."""
        pol = self.policy
        simple = self._bb_simple()
        ticks = int(pol.get("bb_acq_depth_ticks", 10))
        t = self.tick
        pmin = D(str(PRODUCTION_CFG["px_min"]))
        pmax = D(str(PRODUCTION_CFG["px_max"]))
        cap = self._bb_pcap()
        out: Dict[str, D] = {}
        for s in ("YES", "NO"):
            w = saf(s)
            if s in acq:
                if not ((pol.get("bb_acq_hedge_depth") or simple) and
                        pol.get("bb_pair_admit")) or \
                        self._bb_unp(s) < self._bb_unp_min() or \
                        w not in (None, "no_fair", "guard"):
                    continue
                o_ = "NO" if s == "YES" else "YES"
                ref = self.cost[o_] / self.pos[o_]
                ro = self.orders.get((o_, 0))
                if ro is not None and ro["left"] > 0:
                    ref = max(ref, ro["px"])
                for k in range(1, ticks + 1):
                    px = touch[s] - k * t
                    if px < pmin or px <= 0:
                        break
                    if px > pmax or px >= cross[s] or px + ref > cap or \
                            not self._bb_pairing(s, px, cross[s]):
                        continue
                    out[s] = px
                    acq.pop(s, None)
                    pairing.add(s)
                    self.decisions["bb_pairing_depth"] += 1
                    break
                continue
            if not (pol.get("bb_acq_depth") or simple) or s in pairing:
                continue
            guarded = w == "guard"
            if w is not None and not guarded:
                continue
            tp = touch[s]
            in_band = pmin <= tp <= pmax and tp < cross[s]
            edge_fail = w is None and in_band and not self._bb_admit(s, tp)
            if not (edge_fail or (guarded and in_band and
                                  self._bb_admit(s, tp))):
                continue
            fs = None if mid is None else (mid if s == "YES" else ONE - mid)
            for k in range(1, ticks + 1):
                px = tp - k * t
                if px < pmin or px <= 0:
                    break
                if px > pmax or px >= cross[s] or not self._bb_admit(s, px):
                    continue
                if guarded and (fs is None or px > fs - margin):
                    continue
                out[s] = px
                self.decisions["bb_acq_depth"] += 1
                break
        return out

    def _best_bid(self, f: dict, t: float, tick: D,
                  mid: Optional[D], paused: bool = False) -> None:
        """Engine PMUS_BEST_BID_MODE on a recorded frame: one bid per side
        at the touch, kept in the queue unless admission fails at its own
        price, the touch moved >= 1 tick away and re-joining is admissible,
        or a safety reason (no fair, guard, no slot). No pauses, no phase
        qty, no completion logic; caps as the engine."""
        touch = {"YES": f["yes_bid"], "NO": ONE - f["yes_ask"]}
        cross = {"YES": f["yes_ask"], "NO": ONE - f["yes_bid"]}
        margin = tick * int(self.sim["guard_margin_ticks"])
        cap_s = D(str(self.policy.get("bb_per_market_usd", "12")))
        cap_u = D(str(self.policy.get("bb_unpaired_usd", "10")))
        qmax = min(int(self.policy.get("bb_qty", 2)),
                   int(self.policy.get("bb_max_qty", 2)))
        pmin = D(str(PRODUCTION_CFG["px_min"]))
        pmax = D(str(PRODUCTION_CFG["px_max"]))
        targets: Dict[tuple, dict] = {}
        self._why = {}

        def _saf(s_):
            if mid is None or self._fair_side(s_, True) is None:
                return "no_fair"
            if touch[s_] > (mid if s_ == "YES" else ONE - mid) - margin:
                return "guard"
            return None if self.allow_new else "no_slot"
        simple = self._bb_simple()
        if simple and self.policy.get("bb_acq_skip_not_cheap"):
            _saf0 = _saf

            def _saf(s_):           # noqa: F811
                # the guard's "not cheap" leg is not a refusal; no fair
                # (stale / missing intl) still is
                w_ = _saf0(s_)
                if w_ == "guard":
                    return None if self.allow_new else "no_slot"
                return w_
        pairing = {s_ for s_ in ("YES", "NO")
                   if (_saf(s_) in ("no_fair", "guard") or (
                       _saf(s_) is None and not self._bb_admit(
                           s_, touch[s_])))
                   and self._bb_pairing(s_, touch[s_], cross[s_])}
        acq = self._bb_acquisition(touch, cross, pairing, _saf)
        depth = self._bb_acq_depth(touch, cross, pairing, acq, _saf, mid,
                                   margin) if (
            simple or self.policy.get("bb_acq_depth") or
            self.policy.get("bb_acq_hedge_depth")) and acq is not None \
            and DA.acq_mode(self.policy.get("bb_acq")) else {}
        stopped = bool(getattr(self, "loss_stopped", False))
        lad_side = None
        if simple and (int(self.policy.get("bb_acq_ladder") or 1) > 1 or
                       int(self.policy.get("bb_acq_offset_ticks") or 0) > 0):
            fav = getattr(self, "acq_fav", None)
            if fav in ("YES", "NO") and fav not in acq and \
                    fav not in pairing:
                lad_side = fav
            else:
                self.lad = None
        flip_keep: Dict[str, list] = {}
        if simple:
            # engine Engine._bb_flip_keep: the not-favoured side's resting
            # bids are kept only as justified hedges, never blanket-cancelled
            fav_ = getattr(self, "acq_fav", None)
            for s_ in ("YES", "NO"):
                if s_ == fav_ or not (s_ in acq or s_ in pairing) or (
                        s_ not in pairing and _saf(s_) is not None):
                    continue
                ks = self._bb_flip_keep(s_)
                flip_keep[s_] = ks
                for k_ in ks:
                    o_k = self.orders[k_]
                    targets[k_] = {"side": s_, "px": o_k["px"],
                                   "qty": o_k["left"], "role": o_k["role"],
                                   "level": k_[1]}
                n_ = sum(1 for k_, o_k in self.orders.items()
                         if k_[0] == s_ and o_k["left"] > 0) - len(ks)
                if n_ > 0:
                    self.decisions["bb_cancel:acq_flip:not_justified"] += n_
        for s in sorted(("YES", "NO"), key=lambda s_: s_ not in pairing):
            if s == lad_side or flip_keep.get(s):
                continue
            px = depth.get(s, touch[s])
            safety = None if s in pairing or s in depth else _saf(s)
            join = safety is None and pmin <= px <= pmax and \
                px < cross[s] and (s in pairing or self._bb_admit(s, px)) \
                and s not in acq
            o = None if s in flip_keep else self.orders.get((s, 0))
            if o is not None:
                why = None
                if safety:
                    why = "safety:" + safety
                elif s in acq:
                    why = "acquisition:" + acq[s]
                elif s in depth and o["px"] > depth[s]:
                    why = "acq_depth:above_admissible"
                elif s in pairing and D(str(o["left"])) > self._bb_unp(s):
                    why = "economic:pairing_excess"
                elif not self._bb_admit(s, o["px"]) and not (
                        s in pairing and self._bb_pairing(s, o["px"], ONE)):
                    why = "economic:admission_fails"
                elif simple and join and s not in pairing and not stopped \
                        and not paused and o["px"] + tick <= px and \
                        self._bb_size(s, px, [
                            (tg["side"], tg["px"], D(str(tg["qty"])), False)
                            for tg in targets.values()], pairing, cap_s,
                            cap_u, qmax, check_pair=True) > 0:
                    why = "acq_simple:reprice_up"
                if why is None:
                    targets[(s, 0)] = {"side": s, "px": o["px"],
                                       "qty": o["left"], "role": o["role"],
                                       "level": 0}
                    continue
                self.decisions["bb_cancel:" + why] += 1
                self._why[s] = why
            if not join:
                self.decisions["bb_refused:" + (
                    safety or ("acq" if s in acq else "edge"))] += 1
                continue
            if paused:
                self.decisions["bb_refused:pause"] += 1
                continue
            if stopped:
                self.decisions["bb_refused:loss_stop"] += 1
                continue
            o_ = "NO" if s == "YES" else "YES"
            planned = [(tg["side"], tg["px"], D(str(tg["qty"])), False)
                       for tg in targets.values()]
            partners = [p_ for s_, p_, _q, _c in planned if s_ == o_]
            if self.pos[o_] > self.pos[s]:
                partners.append(self.cost[o_] / self.pos[o_])
            if partners and px + max(partners) > \
                    D(str(self.policy.get("bb_pair_cap", "0.97"))):
                self.decisions["bb_pair_cap"] += 1
                continue
            if simple:
                q = self._bb_size(s, px, planned, pairing, cap_s, cap_u,
                                  qmax)
                if q <= 0:
                    self.decisions["bb_market_caps"] += 1
                    continue
                if self._stop_refuses(s, px, q, targets):
                    continue
                targets[(s, 0)] = {"side": s, "px": px, "qty": q,
                                   "role": "extend" if self.pos[s] >
                                   self.pos[o_] else "open", "level": 0}
                continue
            q = D(qmax)
            while q >= 1:
                c = RN1.committed(self.pos, self.cost,
                                  planned + [(s, px, q, False)])
                if c["spend"] <= cap_s and c["unmatched"] <= cap_u:
                    break
                q -= 1
            if s in pairing:
                q = min(q, self._bb_unp(s))
            elif DA.acq_mode(self.policy.get("bb_acq")):
                q = min(q, D(int(self.policy.get("bb_acq_clip", 1))))
            if q < 1:
                self.decisions["bb_market_caps"] += 1
                continue
            if self._stop_refuses(s, px, q, targets):
                continue
            targets[(s, 0)] = {"side": s, "px": px, "qty": q,
                               "role": "extend" if self.pos[s] >
                               self.pos[o_] else "open", "level": 0}
        if lad_side is not None:
            self._bb_ladder(lad_side, touch, cross, depth, _saf, targets,
                            paused or stopped, cap_s, cap_u, qmax, mid,
                            margin, t)
        if self.campaign_room is not None:
            room = self.campaign_room
            for k_ in sorted(targets):
                c_ = D(str(targets[k_]["px"])) * D(str(targets[k_]["qty"]))
                if k_ not in self.orders and c_ > room:
                    del targets[k_]
                    self.decisions["campaign_cap"] += 1
                else:
                    room -= c_
        if self.risk is not None:
            targets = self.risk.filter(self, targets, t)
        self._replace(targets, t)

    # ------------------------------------------------ throughput levers
    def _inside(self, f: dict, want: dict, tick: D) -> dict:
        """Engine PMUS_RN1_TF_INSIDE: an opening/extension is re-priced to
        floor(conservative fair - required edge) when that is AT OR INSIDE
        its side's touch (never at the ask, at most inside_max_ticks above
        the touch); two inside openings over the pair cap go back to their
        ordinary prices."""
        mt = int(self.policy.get("inside_max_ticks", 4))
        cond = self.policy.get("inside_if")        # None | "intl_move"
        out = dict(want)
        for s in ("YES", "NO"):
            tg = out.get(s)
            if tg is None or tg["role"] == "complete":
                continue
            fc = self._fair_side(s, conservative=True)
            if fc is None:
                continue
            if cond == "intl_move" and len(self.tf_fh) > 1:
                d = self.tf_fh[-1][1] - self.tf_fh[0][1]
                if (d if s == "YES" else -d) < \
                        D(str(self.policy.get("inside_move", "0.01"))):
                    continue
            need = self._tf_need(s, tg.get("qty", 0))
            touch = f["yes_bid"] if s == "YES" else ONE - f["yes_ask"]
            s_ask = f["yes_ask"] if s == "YES" else ONE - f["yes_bid"]
            px = ((fc - need) / tick).to_integral_value(
                rounding="ROUND_FLOOR") * tick
            if px < touch:
                continue
            px = min(px, s_ask - tick, touch + mt * tick)
            o = "NO" if s == "YES" else "YES"
            if self.pos[o] > self.pos[s] and self.pos[o] > 0:
                room = ((D(str(PRODUCTION_CFG["pair_cap"])) -
                         self.cost[o] / self.pos[o]) / tick
                        ).to_integral_value(rounding="ROUND_FLOOR") * tick
                px = min(px, room)
            if px <= tg["px"] or px >= s_ask or \
                    px > D(str(PRODUCTION_CFG["px_max"])):
                continue
            out[s] = dict(tg, px=px, inside=True, px0=tg["px"])
            self.decisions["inside"] += 1
        return out

    @staticmethod
    def _inside_pair_cap(want: dict) -> dict:
        """Two openings that survived every test may not together exceed
        the pair cap: inside ones go back to their ordinary prices (as
        the engine does after its trading-first test)."""
        y, n = want.get("YES"), want.get("NO")
        if y and n and y["role"] != "complete" and n["role"] != "complete" \
                and y["px"] + n["px"] > D(str(PRODUCTION_CFG["pair_cap"])):
            want = dict(want)
            for s in ("YES", "NO"):
                if want[s].get("inside"):
                    want[s] = dict(want[s], px=want[s]["px0"], inside=False)
        return want

    def _score(self, f: dict, tick: D, t: float) -> None:
        """Engine pmus_sports_scale.score on the recorded book: fill-rate
        proxy (ticks behind the touch of the bid that keeps the required
        edge, in play or not) x edge. None without a settled fair."""
        from src import pmus_sports_scale as SC
        self.scale_score = None
        best = None
        ins = bool(self.policy.get("inside"))
        for s in ("YES", "NO"):
            fc = self._fair_side(s, conservative=True)
            if fc is None:
                continue
            touch = f["yes_bid"] if s == "YES" else ONE - f["yes_ask"]
            px = ((fc - self._tf_need(s, 0)) / tick).to_integral_value(
                rounding="ROUND_FLOOR") * tick
            px = min(px, touch if ins else touch - tick)
            if px <= 0:
                continue
            row = {"gap_ticks": float((touch - px) / tick),
                   "edge_usd": float(fc - px),
                   "spread_ticks": float((f["yes_ask"] - f["yes_bid"])
                                         / tick),
                   "live": self.start_t is None or t >= self.start_t}
            sc = SC.score(row)
            if sc is not None and (best is None or sc > best):
                best = sc
        self.scale_score = best
        self.scale_t = t
    def _fair_side(self, s: str, conservative: Optional[bool] = None
                   ) -> Optional[D]:
        """The independent fair for side s the trading-first test uses:
        with policy tf_conservative the SETTLED band's least favourable
        bound (engine DA.fair_for(conservative=True)), else the mid."""
        cons = self.policy.get("tf_conservative") if conservative is None \
            else conservative
        b = self.band_now
        if cons:
            if not b or not b.get("settled"):
                return None
            return b["lo"] if s == "YES" else ONE - b["hi"]
        mid = self.fair_now
        if mid is None:
            return None
        return mid if s == "YES" else ONE - mid

    def _tf_need(self, s: str, qty: Any = 0) -> D:
        pol = self.policy
        o = "NO" if s == "YES" else "YES"
        unp = max(ZERO, self.pos[s] + D(str(qty or 0)) - self.pos[o])
        fm = self._fair_side(s, conservative=False)
        return D(str(pol.get("ev_fill_loss", "0"))) + \
            D(str(pol.get("edge_min") or "0")) + \
            D(str(pol.get("conc", "0"))) * unp + \
            (D(str(pol.get("dog_extra", "0")))
             if fm is not None and fm < D("0.5") else ZERO)

    def _reprice(self, f: dict, q: dict, qc: dict, tick: D, p_sides: set,
                 t: float) -> dict:
        """price_mode / size_edge (offline levers; openings and extensions
        only, completions untouched):
          join         rest AT the touch when the edge holds there
          anchor       rest at floor(fair - required edge) when the default
                       price fails the edge (deeper, instead of refusing)
          join_anchor  min(touch, floor(fair - required edge))
          size_edge    [[edge, qty], ...]: the clip rises to qty when the
                       bid's edge vs the fair is >= edge
        A paused side is never joined. The new depths/sizes go back through
        RN1.quotes, so every cap is applied to the new price exactly."""
        pm = self.policy.get("price_mode")
        se = sorted((D(str(a)), D(str(b))) for a, b in
                    (self.policy.get("size_edge") or []))
        amax = int(self.policy.get("anchor_max_ticks", 10))
        d0 = int(qc.get("depth_ticks", 1))
        dside = dict(qc.get("depth_ticks_side") or {})
        touch = {"YES": f["yes_bid"], "NO": ONE - f["yes_ask"]}
        new_d, new_q, px_new = {}, {}, {}
        for s in ("YES", "NO"):
            tg = q.get(s)
            if tg is None or tg["role"] == "complete":
                continue
            fc = self._fair_side(s)
            if fc is None:
                continue
            ds = int(dside.get(s, d0))
            need = self._tf_need(s, tg.get("qty", 0))
            tgt = ((fc - need) / tick).to_integral_value(
                rounding="ROUND_FLOOR") * tick
            px = tg["px"]
            mind = ds if (s in p_sides or pm not in ("join", "join_anchor")
                          ) else 0
            if pm == "join" and mind == 0 and touch[s] <= tgt:
                px = touch[s]
            elif pm in ("anchor", "join_anchor"):
                cap_px = touch[s] - mind * tick
                px = min(cap_px, tgt) if tgt < cap_px else cap_px
                if pm == "anchor" and tgt >= tg["px"]:
                    px = tg["px"]
            d = int(((touch[s] - px) / tick).to_integral_value())
            if d > amax:
                continue
            new_d[s] = d
            px_new[s] = px
            for thr, qq in se:
                if fc - px - need + D(str(self.policy.get("ev_fill_loss",
                                                          "0"))) >= thr:
                    new_q[s] = qq
        if not new_d and not new_q:
            return q
        # two opening bids must not together exceed the pair cap
        if len(px_new) == 2 and \
                px_new["YES"] + px_new["NO"] > D(str(qc["pair_cap"])):
            worse = min(("YES", "NO"), key=lambda s_: (
                (self._fair_side(s_) or ZERO) - px_new[s_]))
            new_d[worse] = int(dside.get(worse, d0))
        qc2 = dict(qc)
        qc2["depth_ticks_side"] = {s: new_d.get(s, int(dside.get(s, d0)))
                                   for s in ("YES", "NO")}
        if new_q:
            base = dict(qc.get("qty_side") or {})
            for s, qq in new_q.items():
                base[s] = str(max(qq, D(str(base.get(s, qc["qty"])))))
            qc2["qty_side"] = base
        self.decisions["repriced"] += 1
        return RN1.quotes(yes_bid=f["yes_bid"], yes_ask=f["yes_ask"],
                          tick=tick, pos=self.pos, cost=self.cost,
                          last_fill_t=self.last_fill_t, now=t,
                          min_qty=D(str(self.sim["min_qty"])), c=qc2)

    def _decompose(self, f: dict, tick: D, dt: float, paused: bool,
                   p_sides: set, targets: Mapping[tuple, dict]) -> None:
        """Time-weighted opportunity accounting (seconds; diagnostic)."""
        if dt <= 0:
            return
        T = self.dec_t
        T["open"] += dt
        ph = "@live" if self.start_t is None or f["t"] >= self.start_t \
            else "@pre"
        T["open" + ph] += dt
        b = self.band_now
        if self.fair_now is not None:
            T["fair_any"] += dt
        if not (b and b.get("settled")):
            return
        T["fair_settled"] += dt
        if paused:
            T["paused"] += dt
        touch = {"YES": f["yes_bid"], "NO": ONE - f["yes_ask"]}
        ask = {"YES": f["yes_ask"], "NO": ONE - f["yes_bid"]}
        d0 = int(PRODUCTION_CFG.get("depth_ticks", 1))
        anyp = False
        for s in ("YES", "NO"):
            fc = self._fair_side(s, conservative=True)
            need = self._tf_need(s, PRODUCTION_CFG["qty"])
            tgt = ((fc - need) / tick).to_integral_value(
                rounding="ROUND_FLOOR") * tick
            if tgt >= ask[s]:
                loc = "cross"
            elif tgt > touch[s]:
                loc = "inside"
            elif tgt == touch[s]:
                loc = "at"
            else:
                gap = touch[s] - tgt          # cents behind the touch
                loc = "behind_le1c" if gap <= D("0.01") else \
                    "behind_le2c" if gap <= D("0.02") else \
                    "behind_le3c" if gap <= D("0.03") else "behind_gt3c"
            T["loc_" + loc] += dt
            q0 = (getattr(self, "_q0", None) or {}).get(s)
            live_ok = q0 is not None and q0["role"] != "complete" and \
                fc - q0["px"] >= need
            if q0 is not None and q0["role"] != "complete":
                T["side_quoted"] += dt
                gl = touch[s] - q0["px"]
                T["qgap_sum"] += float(gl) * dt
            if loc in ("inside", "at"):
                T["loc_at_or_inside" + ph] += dt
            if live_ok:
                anyp = True
                T["side_pass"] += dt
                T["side_pass" + ph] += dt
                if s in p_sides:
                    T["side_pass_paused"] += dt
                if not self.allow_new:
                    T["side_pass_noslot"] += dt
            if any(k_[0] == s and tg.get("role") != "complete"
                   for k_, tg in targets.items()):
                T["side_bid_wanted"] += dt
            if any(o["side"] == s and o["role"] != "complete" and
                   o["active_t"] <= f["t"] for o in self.orders.values()):
                T["side_resting"] += dt
                T["side_resting" + ph] += dt
                for o in self.orders.values():
                    if o["side"] != s or o["role"] == "complete" or \
                            o["active_t"] > f["t"] or o["level"] != 0:
                        continue
                    g_ = touch[s] - o["px"]       # behind the touch
                    T["rest_" + ("ahead" if g_ < 0 else "at" if g_ == 0
                                 else "le1c" if g_ <= D("0.01") else
                                 "le2c" if g_ <= D("0.02") else
                                 "gt2c")] += dt
        if anyp:
            T["mkt_pass"] += dt

    def _tf_why(self, s: str, px: D, mid: Optional[D], vm_now: D,
                tick: D, qty: Any = 0) -> Optional[str]:
        pol = self.policy
        fair_s = None if mid is None else (mid if s == "YES" else ONE - mid)
        if pol.get("tf_conservative"):
            fair_s = self._fair_side(s, conservative=True)
        if pol.get("require_fair") and fair_s is None:
            return "tf_no_fair"
        if pol.get("edge_min") is not None and fair_s is not None:
            o = "NO" if s == "YES" else "YES"
            unp = max(ZERO, self.pos[s] + D(str(qty or 0)) - self.pos[o])
            fm = fair_s if not pol.get("tf_conservative") else \
                (mid if s == "YES" else ONE - mid)
            need = D(str(pol.get("ev_fill_loss", "0"))) + \
                D(str(pol["edge_min"])) + \
                D(str(pol.get("conc", "0"))) * unp + \
                (D(str(pol.get("dog_extra", "0"))) if fm < D("0.5")
                 else ZERO)
            if fair_s - px < need:
                return "tf_negative_ev"
        wk = D(str(pol.get("weaken", "0")))
        if wk > 0 and fair_s is not None and len(self.tf_fh) > 1:
            d = self.tf_fh[-1][1] - self.tf_fh[0][1]
            if s == "NO":
                d = -d
            if d <= -wk:
                return "tf_weakening"
        fs = pol.get("fav_side")
        if fs and fair_s is not None and \
                ((fs == "favorite" and
                  fair_s < D(str(pol.get("fav_min", "0.5")))) or
                 (fs == "underdog" and fair_s >= D("0.5"))):
            return "tf_side"
        if pol.get("falling_s") and self.vmid:
            old = self.vmid[0][1]
            d = (vm_now - old) if s == "YES" else (old - vm_now)
            if d <= -tick * int(pol.get("falling_ticks", 2)):
                return "tf_falling"
        return None

    def _replace(self, targets: Mapping[tuple, dict], t: float) -> None:
        lat = float(self.sim["latency_s"])
        rt = self.tick * int(self.sim["reprice_ticks"])
        kd = self.tick * int(self.sim.get("keep_deeper_ticks") or 0)
        n_c0, n_p0 = self.cancels, self.decisions.get("placed", 0)
        try:
            self._replace_inner(targets, t, lat, rt, kd)
        finally:
            if self.cancels > n_c0:
                self.decisions["cancel_steps"] += 1
            if self.decisions.get("placed", 0) > n_p0:
                self.decisions["place_steps"] += 1

    def _replace_inner(self, targets: Mapping[tuple, dict], t: float,
                       lat: float, rt: D, kd: D) -> None:
        for k, o in list(self.orders.items()):
            tg = targets.get(k)
            if tg is not None and abs(tg["px"] - o["px"]) < rt and \
                    o["left"] <= D(str(tg["qty"])) and \
                    tg.get("role") == o["role"]:
                continue
            if kd > 0 and tg is not None and tg.get("role") == o["role"] \
                    and o["role"] != "complete" and k[1] == 0 and \
                    ZERO < tg["px"] - o["px"] <= kd and \
                    o["left"] <= D(str(tg["qty"])):
                self.decisions["kept_deeper"] += 1
                continue                 # resting below target: kept
            o["dies_t"] = t + lat
            o["cancel_why"] = "repriced" if tg is not None else \
                (getattr(self, "_why", None) or {}).get(k[0]) or "no_target"
            self.dying.append(o)
            self.cancels += 1
            del self.orders[k]
        for k, tg in targets.items():
            if k in self.orders:
                continue
            if self.pace is not None and tg.get("role") != "complete":
                n_, h_ = self.pace
                while h_ and t - h_[0] >= 60.0:
                    h_.popleft()
                if len(h_) >= n_:
                    self.decisions["paced"] += 1
                    continue
                h_.append(t)
            if self.risk is not None and tg.get("role") != "complete" \
                    and not self.risk.gate(self, tg, t):
                self.decisions["risk_gate"] += 1
                continue
            self.orders[k] = {"side": tg["side"], "px": D(str(tg["px"])),
                              "left": D(str(tg["qty"])),
                              "inside": bool(tg.get("inside")),
                              "role": tg.get("role"),
                              "level": tg.get("level", 0),
                              "active_t": t + lat, "dies_t": None,
                              "placed_t": t}
            if self.sim.get("decompose"):
                self.order_log.append(self.orders[k])
            self.decisions["placed"] += 1

    def result(self) -> Dict[str, Any]:
        y, n = self.pos["YES"], self.pos["NO"]
        m = min(y, n)
        avg = {s: (self.cost[s] / self.pos[s]) if self.pos[s] else ZERO
               for s in ("YES", "NO")}
        matched_cost = m * (avg["YES"] + avg["NO"])
        matched_pnl = m - matched_cost
        rs = "YES" if y > n else "NO" if n > y else None
        rq = abs(y - n)
        rcost = rq * avg[rs] if rs else ZERO
        rval = None
        if self.outcome is not None and rs:
            win = (self.outcome == 1) == (rs == "YES")
            rval = rq * (ONE if win else ZERO)
        resid_pnl = (rval - rcost) if rval is not None else None
        settled = self.outcome is not None
        return {"slug": self.slug, "settled": settled,
                "fills": len(self.fills),
                "contracts": str(sum((f["qty"] for f in self.fills), ZERO)),
                "spend": str(self.spend), "pos": {k: str(v) for k, v in
                                                   self.pos.items()},
                "matched_qty": str(m), "matched_pnl": str(matched_pnl),
                "residual_side": rs, "residual_qty": str(rq),
                "residual_cost": str(rcost),
                "residual_pnl": None if resid_pnl is None else str(resid_pnl),
                "trading_pnl": None if resid_pnl is None and rs else
                str(matched_pnl + (resid_pnl or ZERO)),
                "decisions": dict(self.decisions),
                "cancels": self.cancels,
                **({"measure": dict(getattr(self, "meas", {}) or {})}
                   if self.sim.get("measure") else {}),
                "stale_fills": self.stale_fills,
                **({"fill_list": list(self.fills)}
                   if self.sim.get("keep_fills") else {})}


class ScaleRisk:
    """Shared portfolio risk and the scale allocator for the replay (the
    engine's campaign loss stop counting resting bids, the aggregate
    unpaired ceiling, and pmus_sports_scale's resting-exposure budget and
    slot assignment). `cfg` = SIM "scale". THEORETICAL like everything
    here: realized results enter the stop when a game's recording ends."""

    def __init__(self, cfg: Mapping[str, Any]):
        self.c = dict(cfg)
        self.stop = D(str(cfg.get("stop") or "0"))
        self.cap = D(str(cfg.get("unpaired") or "1e9"))
        self.fr = D(str(cfg.get("fraction", "0.9")))
        self.alloc = bool(cfg.get("alloc"))
        self.margin = float(cfg.get("margin", 0.25))
        self.unp: Dict[str, D] = {}
        self.rest: Dict[str, D] = {}
        self.wanted: Dict[str, tuple] = {}
        self.realized = ZERO
        self.stopped_t: Optional[float] = None
        self.stats = defaultdict(int)
        self.peak_worst = ZERO
        self.min_realized = ZERO
        self.q: Dict[str, D] = {}             # contracts at risk
        self.peak_contracts = ZERO

    @staticmethod
    def _rest_of(m: "Market", extra: Optional[dict] = None) -> D:
        side = {"YES": ZERO, "NO": ZERO}
        for o in m.orders.values():
            if o["role"] != "complete":
                side[o["side"]] += o["px"] * o["left"]
        if extra is not None:
            side[extra["side"]] += D(str(extra["px"])) * D(str(extra["qty"]))
        return max(side.values())

    def note(self, m: "Market") -> None:
        y, n = m.pos["YES"], m.pos["NO"]
        hv = "YES" if y > n else "NO"
        self.unp[m.slug] = (abs(y - n) * m.cost[hv] / m.pos[hv]) \
            if y != n else ZERO
        self.rest[m.slug] = self._rest_of(m)
        rq = {"YES": ZERO, "NO": ZERO}
        for o in m.orders.values():
            if o["role"] != "complete":
                rq[o["side"]] += o["left"]
        self.q[m.slug] = abs(y - n) + max(rq.values())
        qq = sum(self.q.values(), ZERO)
        if qq > self.peak_contracts:
            self.peak_contracts = qq
        w = -self.worst()
        if w > self.peak_worst:
            self.peak_worst = w
        if self.realized < self.min_realized:
            self.min_realized = self.realized

    def worst(self) -> D:
        """realized - unpaired worthless - every resting opening bid."""
        return self.realized - sum(self.unp.values(), ZERO) - \
            sum(self.rest.values(), ZERO)

    def room(self) -> D:
        u = sum(self.unp.values(), ZERO)
        rooms = [self.cap - u]
        if self.stop > 0:
            rooms.append(self.stop + min(self.realized, ZERO) - u)
        return max(ZERO, min(rooms))

    def gate(self, m: "Market", tg: Mapping[str, Any], t: float) -> bool:
        """The engine's final gate: the new opening may not take the worst
        case to the stop or the unpaired ceiling."""
        new = self._rest_of(m, dict(tg)) - self._rest_of(m)
        others = sum(self.rest.values(), ZERO)
        if self.stop > 0 and self.realized <= -self.stop:
            self.stopped_t = self.stopped_t or t
            self.stats["stop_realized"] += 1
            return False
        if others + new >= self.room() and self.stop > 0 or \
                sum(self.unp.values(), ZERO) + others + new > self.cap:
            self.stats["gate_refused"] += 1
            return False
        return True

    def filter(self, m: "Market", targets: Mapping[tuple, dict],
               t: float) -> Mapping[tuple, dict]:
        opens = [tg for tg in targets.values()
                 if tg.get("role") != "complete"]
        if not opens:
            self.wanted.pop(m.slug, None)
            return targets
        side = {"YES": ZERO, "NO": ZERO}
        for tg in opens:
            side[tg["side"]] += D(str(tg["px"])) * D(str(tg["qty"]))
        self.wanted[m.slug] = (max(side.values()), m.scale_score, t,
                               any(o["role"] != "complete"
                                   for o in m.orders.values()))
        if not self.alloc:
            return targets
        room = self.room() * self.fr

        def dens(item):
            sl, (cost, sc, _t, resting) = item
            if sc is None:
                return (1, 0.0, sl)
            v = sc * ((1.0 + self.margin) if resting else 1.0)
            return (0, -(v / float(cost) if cost > 0 else 1e18), sl)
        used = ZERO
        ok = False
        for sl, row in sorted(((sl, r) for sl, r in self.wanted.items()
                               if t - r[2] <= 30.0), key=dens):
            if used + row[0] <= room:
                used += row[0]
                if sl == m.slug:
                    ok = True
                    break
            elif sl == m.slug:
                break
        if ok:
            return targets
        self.stats["alloc_denied"] += 1
        return {k: tg for k, tg in targets.items()
                if tg.get("role") == "complete"}


def run(frames_by_slug: Mapping[str, List[dict]],
        meta: Mapping[str, Mapping[str, Any]],
        policy: Mapping[str, Any],
        sim: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """Replay every market in time order (so concurrent capital is real).
    `meta[slug]` = {"tick": "0.01", "outcome_yes": 0|1|None,
    "flip": bool}. Markets without alignment or settlement are skipped and
    listed."""
    s = dict(SIM_DEFAULTS)
    s.update(sim or {})
    mk: Dict[str, Market] = {}
    skipped = {}
    events = []
    for slug, fr in frames_by_slug.items():
        m = meta.get(slug) or {}
        if m.get("flip") is None:
            skipped[slug] = "intl_not_aligned"
            continue
        if m.get("outcome_yes") is None:
            skipped[slug] = "no_settlement"
            continue
        mk[slug] = Market(slug, D(str(m.get("tick") or "0.01")),
                          m["outcome_yes"], policy, s)
        if m.get("start_t") is not None:
            mk[slug].start_t = float(m["start_t"])
        events += [(f["t"], slug, f) for f in fr]
    events.sort(key=lambda e: e[0])
    last_t = {sl: fr[-1]["t"] for sl, fr in frames_by_slug.items() if fr}
    kmax = s.get("max_markets")
    cu = None if s.get("campaign_usd") is None else D(str(s["campaign_usd"]))
    holders: Dict[str, float] = {}      # slug -> idle since
    slot_start: Dict[str, float] = {}
    want_t: Dict[str, float] = {}
    cool: Dict[str, float] = {}
    rot = float(s.get("flat_rotate_s") or 0)
    rotations = 0
    econ = bool(s.get("econ_rotate")) and kmax is not None
    e_margin, e_min = D(str(s["rot_margin"])), D(str(s["rot_min_edge"]))
    e_hold, e_back = float(s["rot_min_hold_s"]), float(s["rot_backoff_s"])
    e_gap, e_sel = float(s["rot_gap_s"]), float(s["rot_select_s"])
    e_age = float(s["rot_edge_max_age_s"])
    e_persist = float(s.get("rot_persist_s") or 0.0)
    e_seen: Dict[str, float] = {}
    pend: Optional[tuple] = None        # (holder, candidate, t_confirm)
    e_last_rot, e_last_eval = -1e18, -1e18
    hold_back: Dict[str, float] = {}
    econ_log: List[dict] = []
    if s.get("open_pace_per_min"):
        pace = (int(s["open_pace_per_min"]), deque())
        for m_ in mk.values():
            m_.pace = pace
    scale = s.get("scale")
    risk = ScaleRisk(scale) if scale else None
    tracked: Dict[str, float] = {}        # slug -> since (scale slots)
    sc_last = -1e18
    sc_swaps = 0
    settled: set = set()
    if risk is not None:
        for m_ in mk.values():
            m_.risk = risk
    slot_s = 0.0
    peak, out_cost = ZERO, {}
    rest_cost: Dict[str, D] = {}
    unp_cost: Dict[str, D] = {}
    cap_int, rest_int, t_prev, t_first = 0.0, 0.0, None, None
    rest_n: Dict[str, int] = {}
    restn_int, restn_peak, restm_int = 0.0, 0, 0.0
    unp_int, unp_peak, commit_peak = 0.0, ZERO, ZERO
    gap_s = s.get("max_gap_s")
    hole_s = 0.0
    act_s = s.get("activity_s")
    act_first: Dict[str, float] = {}
    act_chg: Dict[str, float] = {}
    act_prev: Dict[str, tuple] = {}
    act_yields = 0

    stop_usd = None if s.get("loss_stop_usd") is None else \
        D(str(s["loss_stop_usd"]))
    fin = sorted((lt_, sl) for sl, lt_ in last_t.items() if sl in mk)
    fin_i, stop_real = 0, ZERO
    stop_open: Dict[str, D] = {}

    def _worst_of(x: "Market") -> D:
        legs = [(o["side"], o["px"], o["left"]) for o in x.orders.values()
                if o["left"] > 0]
        return min(x.pos["YES"], x.pos["NO"]) - x.cost["YES"] - \
            x.cost["NO"] - RN1.resting_loss_add(x.pos, legs)

    def _active(sl: str, now: float) -> bool:
        c_ = act_chg.get(sl)
        if c_ is not None and now - c_ <= float(act_s):
            return True
        # unknown (observed for less than act_s) counts as active
        return now - act_first.get(sl, now) < float(act_s) and c_ is None
    for t, slug, f in events:
        m = mk[slug]
        if act_s:
            k_ = (f.get("yes_bid"), f.get("yes_ask"))
            v_ = f.get("vol")
            pv = act_prev.get(slug)
            act_first.setdefault(slug, t)
            if pv is not None and (pv[0] != k_ or (
                    v_ is not None and pv[1] is not None and v_ > pv[1])):
                act_chg[slug] = t
            act_prev[slug] = (k_, v_ if v_ is not None else
                              (pv[1] if pv else None))
        m.fills_at(f)
        if kmax is not None:
            for sl in [sl for sl in holders if last_t.get(sl, t) < t]:
                del holders[sl]                # game over: slot freed
            m.allow_new = (slug in holders or len(holders) < int(kmax)) \
                and t >= cool.get(slug, 0.0)
            if act_s and slug not in holders and not _active(slug, t):
                m.allow_new = False
            ns0 = m.decisions.get("no_slot", 0)
        if cu is not None:
            m.campaign_room = cu - sum(out_cost.values(), ZERO) - (
                sum(rest_cost.values(), ZERO) - rest_cost.get(slug, ZERO))
        if risk is not None:
            n_sl = int(scale.get("slots") or 0)
            # a finished game leaves the book: its result is realized
            for sl in [sl for sl in list(mk) if sl not in settled and
                       last_t.get(sl, t) < t]:
                settled.add(sl)
                tracked.pop(sl, None)
                # its bids are gone with the market
                mk[sl].orders.clear()
                rest_cost[sl] = ZERO
                rest_n[sl] = 0
                r_ = mk[sl].result()
                if r_["trading_pnl"] is not None:
                    risk.realized += D(r_["trading_pnl"])
                risk.unp.pop(sl, None)
                risk.q.pop(sl, None)
                if risk.realized < risk.min_realized:
                    risk.min_realized = risk.realized
                risk.rest.pop(sl, None)
                risk.wanted.pop(sl, None)
            if n_sl and t - sc_last >= float(scale.get("sel_s", 20.0)):
                sc_last = t

                def _pinned(x: "Market") -> bool:
                    return bool(x.orders) or bool(x.dying) or \
                        x.pos["YES"] != 0 or x.pos["NO"] != 0
                cands = sorted(
                    ((x.scale_score, sl) for sl, x in mk.items()
                     if sl not in tracked and sl not in settled and
                     x.scale_score is not None and x.scale_score > 0 and
                     t - x.scale_t <= 30.0), reverse=True)
                for sc_, sl in cands:
                    if len(tracked) < n_sl:
                        tracked[sl] = t
                        continue
                    if not scale.get("alloc"):
                        break
                    # ARMED markets (flat, nothing resting) yield to a
                    # better-scoring candidate; inventory / resting never
                    armed = sorted(
                        ((mk[a].scale_score if mk[a].scale_score is not
                          None and t - mk[a].scale_t <= 30.0 else -1.0, a)
                         for a, since in tracked.items()
                         if not _pinned(mk[a]) and t - since >=
                         float(scale.get("armed_hold_s", 60.0))))
                    if not armed or sc_ <= max(armed[0][0], 0.0) * (
                            1.0 + float(scale.get("margin", 0.25))):
                        break
                    del tracked[armed[0][1]]
                    tracked[sl] = t
                    sc_swaps += 1
                if not scale.get("alloc"):
                    # without the allocator a flat idle market leaves
                    # after release_idle_s (the engine's idle release)
                    for a in [a for a, since in tracked.items()
                              if not _pinned(mk[a]) and t - max(
                                  since, mk[a].last_want_t) >=
                              float(s["release_idle_s"])]:
                        del tracked[a]
            m.allow_new = (slug in tracked) if n_sl else True
        if stop_usd is not None:
            while fin_i < len(fin) and fin[fin_i][0] < t:
                sl_ = fin[fin_i][1]
                fin_i += 1
                stop_real += D(mk[sl_].result()["trading_pnl"] or "0")
                stop_open.pop(sl_, None)
            stop_open[slug] = _worst_of(m)
            m.stop_room = stop_real + sum(stop_open.values(), ZERO) + \
                stop_usd
            m.loss_stopped = m.stop_room <= 0
            if m.loss_stopped:
                m.decisions["loss_stop_steps"] += 1
        m.decide(f, meta[slug]["flip"])
        if stop_usd is not None:
            stop_open[slug] = _worst_of(m)
        if risk is not None:
            risk.note(m)
            if any(o["role"] != "complete" for o in m.orders.values()):
                m.last_want_t = t
        if econ and pend is not None and t >= pend[2]:
            h_, c_, _tc = pend
            pend = None
            mh = mk[h_]
            if h_ in holders and mh.pos["YES"] == 0 and \
                    mh.pos["NO"] == 0 and not mh.orders:
                # cancel confirmed, still flat: the slot moves
                del holders[h_]
                cool[h_] = t + e_back
                if c_ not in holders and len(holders) < int(kmax):
                    holders[c_] = t
                    slot_start[c_] = t
                rotations += 1
                e_last_rot = t
            else:
                cool.pop(h_, None)       # a fill raced the cancel: kept
                hold_back[h_] = t + e_back
        if econ and t - e_last_eval >= e_sel:
            e_last_eval = t
            for sl, x in mk.items():
                if sl not in holders and x.touch_edge is not None and \
                        t - x.touch_t <= e_age and x.touch_edge >= e_min:
                    e_seen.setdefault(sl, t)
                else:
                    e_seen.pop(sl, None)
        if econ and pend is None and len(holders) >= int(kmax) and \
                e_last_eval == t and t - e_last_rot >= e_gap:
            cands = [(x.touch_edge, sl) for sl, x in mk.items()
                     if sl not in holders and x.touch_edge is not None
                     and t - x.touch_t <= e_age and t >= cool.get(sl, 0.0)
                     and last_t.get(sl, t) > t
                     and t - e_seen.get(sl, t) >= e_persist]
            pool = [(x.touch_edge, sl) for sl, x in
                    ((sl, mk[sl]) for sl in holders)
                    if x.touch_edge is not None and t - x.touch_t <= e_age
                    and x.pos["YES"] == 0 and x.pos["NO"] == 0
                    and not x.dying
                    and all(o["role"] != "complete" and o["active_t"] <= t
                            and not o.get("filled")
                            for o in x.orders.values())
                    and t - slot_start.get(sl, t) >= e_hold
                    and t >= hold_back.get(sl, 0.0)]
            if cands and pool:
                ce, cs = max(cands, key=lambda z: (z[0], z[1]))
                he, hs = min(pool, key=lambda z: (z[0], z[1]))
                if ce >= e_min and ce - he >= e_margin:
                    mk[hs]._replace({}, t)
                    cool[hs] = t + e_back      # no new bid while it leaves
                    pend = (hs, cs, t + float(s["latency_s"]))
                    econ_log.append({"t": t, "out": hs, "into": cs,
                                     "out_edge": str(he),
                                     "in_edge": str(ce)})
        if kmax is not None:
            y_, n_ = m.pos["YES"], m.pos["NO"]
            settled_ok = y_ == n_ and (y_ == 0 or s.get("release_balanced"))
            if m.decisions.get("no_slot", 0) > ns0:
                want_t[slug] = t
            if slug not in holders:
                if any(o["role"] != "complete" for o in m.orders.values()):
                    holders[slug] = t
                    slot_start[slug] = t
            elif rot and settled_ok and \
                    t - max(slot_start.get(slug, t),
                            max(m.last_fill_t.values(), default=0.0)) >= rot \
                    and any(t - wt <= 30.0 for sl, wt in want_t.items()
                            if sl != slug and sl not in holders):
                # FLAT ROTATION: a flat market that has held a slot this
                # long without a fill yields it to a waiting candidate
                m._replace({}, t)
                del holders[slug]
                cool[slug] = t + float(s.get("rotate_cooldown_s", 60.0))
                rotations += 1
            elif act_s and y_ == 0 and n_ == 0 and \
                    not _active(slug, t) and \
                    not any(o["role"] == "complete" for o in
                            m.orders.values()) and \
                    any(t - wt <= 30.0 and _active(sl, t)
                        for sl, wt in want_t.items()
                        if sl != slug and sl not in holders):
                # ACTIVITY: a flat, inactive holder yields to an active
                # waiting market
                m._replace({}, t)
                del holders[slug]
                cool[slug] = t + float(s.get("rotate_cooldown_s", 60.0))
                act_yields += 1
            elif m.orders or not settled_ok:
                holders[slug] = t
            elif t - holders[slug] >= float(s["release_idle_s"]):
                del holders[slug]
        if t_prev is not None and t > t_prev and gap_s and \
                t - t_prev > float(gap_s):
            hole_s += t - t_prev     # nothing recorded: not in any average
        elif t_prev is not None and t > t_prev:
            dt = t - t_prev
            cap_int += float(sum(out_cost.values(), ZERO) +
                             sum(rest_cost.values(), ZERO)) * dt
            rest_int += float(sum(rest_cost.values(), ZERO)) * dt
            restn_int += sum(rest_n.values()) * dt
            restm_int += sum(1 for v_ in rest_n.values() if v_) * dt
            unp_int += float(sum(unp_cost.values(), ZERO)) * dt
            slot_s += len(holders) * dt
        t_first = t if t_first is None else t_first
        t_prev = t
        out_cost[slug] = m.cost["YES"] + m.cost["NO"]
        rest_cost[slug] = sum((o["px"] * o["left"]
                               for o in m.orders.values()), ZERO)
        rest_n[slug] = sum(1 for o in m.orders.values()
                           if o["role"] != "complete")
        restn_peak = max(restn_peak, sum(rest_n.values()))
        y_, n_ = m.pos["YES"], m.pos["NO"]
        hv = "YES" if y_ > n_ else "NO"
        unp_cost[slug] = (abs(y_ - n_) * m.cost[hv] / m.pos[hv]) \
            if y_ != n_ else ZERO
        tot = sum(out_cost.values(), ZERO)
        if tot > peak:
            peak = tot
        uu = sum(unp_cost.values(), ZERO)
        if uu > unp_peak:
            unp_peak = uu
        cc = tot + sum(rest_cost.values(), ZERO)
        if cc > commit_peak:
            commit_peak = cc
    # RECORDED seconds: holes in the recording are in no average and no
    # per-hour rate
    span = (t_prev - t_first - hole_s) if t_prev is not None and \
        t_first is not None else 0.0
    capital = {"time_weighted_deployed_usd": round(cap_int / span, 4)
               if span else 0.0,
               "time_weighted_resting_usd": round(rest_int / span, 4)
               if span else 0.0, "span_s": round(span, 1),
               "hole_s": round(hole_s, 1),
               "paused_market_s": round(sum(m.paused_s
                                            for m in mk.values()), 1),
               "time_weighted_unpaired_usd": round(unp_int / span, 4)
               if span else 0.0,
               "peak_unpaired_usd": str(unp_peak),
               "time_weighted_resting_opening_orders":
                   round(restn_int / span, 3) if span else 0.0,
               "time_weighted_markets_resting":
                   round(restm_int / span, 3) if span else 0.0,
               "peak_resting_opening_orders": restn_peak,
               "peak_committed_usd": str(commit_peak),
               "slot_occupancy": round(slot_s / span, 3) if span else 0.0,
               "rotations": rotations, "activity_yields": act_yields,
               **({"scale": {"swaps": sc_swaps, **dict(risk.stats),
                             "realized": str(risk.realized),
                             "peak_worst_usd": str(risk.peak_worst),
                             "min_realized_usd": str(risk.min_realized),
                             "peak_contracts_at_risk":
                                 str(risk.peak_contracts),
                             "stopped_t": risk.stopped_t}}
                  if risk is not None else {}),
               **({"econ_rotations": econ_log} if econ else {}),
               "label": "deployed = filled inventory cost + resting bid "
                        "value, summed over every market in the recording"}
    rows = [m.result() for m in mk.values()]
    out = summarise(rows, peak, skipped, policy, s)
    out["capital"] = capital
    if s.get("decompose"):
        out["markets_obj"] = mk
    return out


def summarise(rows: List[dict], peak: D, skipped: Mapping[str, str],
              policy: Mapping[str, Any], sim: Mapping[str, Any]
              ) -> Dict[str, Any]:
    tr = [r for r in rows if r["trading_pnl"] is not None]
    tot = sum((D(r["trading_pnl"]) for r in tr), ZERO)
    mat = sum((D(r["matched_pnl"]) for r in tr), ZERO)
    res = sum((D(r["residual_pnl"]) for r in tr
               if r["residual_pnl"] is not None), ZERO)
    spend = sum((D(r["spend"]) for r in rows), ZERO)
    per_m = [float(D(r["trading_pnl"])) for r in tr if int(r["fills"])]
    n = len(per_m)
    mean = sum(per_m) / n if n else 0.0
    se = (sum((x - mean) ** 2 for x in per_m) / (n - 1) / n) ** 0.5 \
        if n > 1 else None
    return {
        "label": "THEORETICAL: recorded books, modelled fills; not realized",
        "policy": {k: v for k, v in policy.items()},
        "sim": {k: v for k, v in sim.items()},
        "markets": len(rows), "markets_traded": n,
        "skipped": dict(skipped),
        "fills": sum(int(r["fills"]) for r in rows),
        "contracts": str(sum((D(r["contracts"]) for r in rows), ZERO)),
        "spend_usd": str(spend),
        "1_settled_trading_pnl_after_fees_usd": str(tot),
        "fees_usd": "0", "fee_basis": "maker-only, PMUS maker fee 0",
        "2_confirmed_maker_rebates_usd": "0",
        "3_confirmed_liquidity_rewards_usd": "0",
        "4_total_realized_net_usd": "0 (backtest: nothing is realized)",
        "5_modelled_incentives_usd": "0 (no reward programme recorded for "
                                     "these markets; not modelled)",
        "6_matched_pnl_usd": str(mat), "6_residual_pnl_usd": str(res),
        "7_peak_capital_usd": str(peak),
        "7_return_on_peak_capital": None if not peak else
        str((tot / peak).quantize(D("0.0001"))),
        "7_capital_turnover": None if not peak else
        str((spend / peak).quantize(D("0.01"))),
        "per_market_mean_usd": round(mean, 4),
        "per_market_se_usd": None if se is None else round(se, 4),
        "rows": rows,
    }


def fetch_meta(slugs: Iterable[str], cache_path: str,
               get: Any = None) -> Dict[str, Dict[str, Any]]:
    """Tick and settlement for each US slug from the PMUS public market
    record (`/v1/market/slug/{slug}`: the long side's `price` is 1 or 0
    once settled), cached to `cache_path`. Public GETs only."""
    cache: Dict[str, Dict[str, Any]] = {}
    if os.path.exists(cache_path):
        cache = json.load(open(cache_path))
    if get is None:
        import urllib.request

        def get(path: str) -> Any:
            req = urllib.request.Request(
                "https://gateway.polymarket.us" + path,
                headers={"User-Agent": "research-client"})
            with urllib.request.urlopen(req, timeout=15) as r:  # noqa: S310
                return json.load(r)
    for s in slugs:
        if s in cache and cache[s].get("outcome_yes") is not None:
            continue
        try:
            m = (get("/v1/market/slug/%s" % s) or {}).get("market") or {}
            out = None
            if m.get("closed"):
                for sd in m.get("marketSides") or []:
                    if sd.get("long") and str(sd.get("price")) in ("0", "1"):
                        out = int(str(sd["price"]))
            cache[s] = {"tick": str(m.get("orderPriceMinTickSize") or
                                    "0.01"),
                        "outcome_yes": out, "closed": m.get("closed")}
        except Exception as exc:                          # noqa: BLE001
            cache[s] = {"tick": "0.01", "outcome_yes": None,
                        "error": type(exc).__name__}
    with open(cache_path, "w") as fh:
        json.dump(cache, fh, indent=1, sort_keys=True)
    return cache
