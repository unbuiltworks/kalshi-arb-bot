"""RC1: maker-only vs adaptive maker/taker COMPLETION (3 Dec 2026).
SIMULATED from recorded books; nothing here is a fill, nothing is realized.

    python3 analysis/l5/sports/rc1_completion_20261203/completion_cmp.py
    (uses the committed tapes/; or ATP_S=<root with rec_tennis/ eecap/out/>)

Minimal extension of the existing ATP-hybrid replay harness (sim.py, copied
unchanged from analysis/l5-atp-hybrid-20261203 @ 1beac1765): the favourite-
simple maker (config A) is replayed twice on the same tapes:

  A  maker-only completion: the pairing hedge rests at the highest tick
     <= its touch with price + held average <= 0.97 (sim.Mkt.hedges).
  B  adaptive: identical, plus Engine._atc_pass (PMUS_ADAPTIVE_TAKER_COMPLETE)
     re-stated: on each engine pass with an unpaired leg and no vol/jump
     pause, if light-side ask + held average + taker fee per contract
     (pmus_fees.taker_fee_order, banker's per order) <= 0.97, the resting
     hedge is cancelled and an IOC BUY at that ask for min(unpaired,
     displayed ask size) is sent; it fills at the NEXT sample's ask if that
     is <= the limit, size <= the displayed ask there (sim.py's taker fill
     model). An unfilled IOC is not retried on the same (bid, ask, pos).

Per market and total: completed pairs (min(YES, NO) at the end), average
pair cost (avg YES + avg NO), fees, residual held to settlement (contracts
and cost), settlement-only net (cash + venue settlement value - fees), and
time-to-complete per imbalance episode (imbalance > 0.005 -> back to <=
0.005; episodes still open at the tape end are counted as open).
"""
import json
import os
import statistics
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sim  # noqa: E402

EPS = 0.005


class MktC(sim.Mkt):
    def __init__(self, slug, smp, c, settle, adaptive=False):
        super().__init__(slug, smp, c, settle)
        self.adaptive = adaptive
        self.ep_open = None
        self.episodes = []          # (t0, t1)
        self.pending = None         # IOC: (side, limit, q, sig, t)
        self.nofill_sig = None
        self.atc = {"sent": 0, "filled": 0, "nofill": 0, "contracts": 0.0,
                    "declined_fee": 0, "declined_fee_only": 0,
                    "declined_pause": 0}
        self._pause = None
        self._last = None

    def _track(self, t):
        imb = abs(self.pos["YES"] - self.pos["NO"])
        if imb > EPS and self.ep_open is None:
            self.ep_open = t
        elif imb <= EPS and self.ep_open is not None:
            self.episodes.append((self.ep_open, t))
            self.ep_open = None

    def do_fills(self, s0, s1):
        super().do_fills(s0, s1)
        if self.pending is not None:
            side, lim, q, sig, t_sent = self.pending
            self.pending = None
            _bk, _t, x1 = sim.side_book(s1, side)
            avail = s1.aq if side == "YES" else s1.bq
            # only the sample right after the send can fill it (IOC)
            fq = round(min(q, avail), 2) if x1 <= lim + 1e-9 and \
                abs(s0.t - t_sent) < 1e-9 else 0.0
            if fq >= 0.01:
                fee = sim.tfee(x1, fq)
                self.pos[side] += fq
                self.cost[side] += fq * x1
                self.cash -= fq * x1
                self.fees += fee
                self.fills.append((s1.t, side, x1, fq, "taker_complete",
                                   sim.side_mid(s0, side)))
                self.atc["filled"] += 1
                self.atc["contracts"] += fq
            else:
                self.atc["nofill"] += 1
                self.nofill_sig = sig
        self._track(s1.t)

    def maker_pass(self, s, prob, pause, rate_h):
        self._pause = pause
        self._last = s
        super().maker_pass(s, prob, pause, rate_h)

    def hedges(self, s, touch, cross):
        super().hedges(s, touch, cross)
        if not self.adaptive:
            return
        for side in ("YES", "NO"):
            other = "NO" if side == "YES" else "YES"
            unp = round(self.unpaired(side) - 1e-9, 2)
            if unp < 0.01:
                continue
            if self._pause:
                self.atc["declined_pause"] += 1
                continue
            px = cross[side]
            if not (float(sim.RN1.PX_MIN) <= px <= float(sim.RN1.PX_MAX)):
                continue
            sig = (side, s.b, s.a, round(self.pos["YES"], 4),
                   round(self.pos["NO"], 4))
            if sig == self.nofill_sig:
                continue
            disp = s.aq if side == "YES" else s.bq
            q = round(min(unp, disp), 2)
            if q < 0.01:
                continue
            fee_pc = sim.tfee(px, q) / q
            if px + self.avg(other) + fee_pc > 0.97 + 1e-9:
                self.atc["declined_fee"] += 1
                if px + self.avg(other) <= 0.97 + 1e-9:
                    # inside the cap before the fee, outside after it
                    self.atc["declined_fee_only"] += 1
                continue
            # cancel the resting maker completion first, then the IOC
            self.orders = [o for o in self.orders if o["side"] != side]
            self.pending = (side, px, q, sig, s.t)
            self.atc["sent"] += 1

    def summary(self):
        r = super().summary()
        end = self.smp[-1].t if self.smp else 0.0
        y, n = self.pos["YES"], self.pos["NO"]
        pairs = min(y, n)
        avg_pair = (self.cost["YES"] / y + self.cost["NO"] / n) \
            if y > 1e-9 and n > 1e-9 else None
        heavy = "YES" if y > n else "NO"
        resid = abs(y - n)
        resid_cost = resid * (self.cost[heavy] / self.pos[heavy]) \
            if resid > EPS and self.pos[heavy] > 0 else 0.0
        ttc = [t1 - t0 for t0, t1 in self.episodes]
        r.update({
            "pairs": round(pairs, 4),
            "avg_pair_cost": None if avg_pair is None else round(avg_pair, 4),
            "residual_contracts": round(resid if resid > EPS else 0.0, 4),
            "residual_cost_usd": round(resid_cost, 4),
            "episodes_closed": len(ttc),
            "episodes_open_at_end": 1 if self.ep_open is not None else 0,
            "open_episode_age_s": None if self.ep_open is None
            else round(end - self.ep_open, 1),
            "ttc_s": [round(x, 1) for x in ttc],
            "atc": dict(self.atc, contracts=round(self.atc["contracts"], 4)),
        })
        return r


def run_cfg(c, data, st, adaptive):
    return [MktC(sl, sim.selectable(v), c, st.get(sl), adaptive).run()
            for sl, v in sorted(data.items())
            if len(sim.selectable(v)) >= 10]


def totals(res):
    rows = [r for r in res if r["trade_pnl"] is not None]
    ttc = [x for r in rows for x in r["ttc_s"]]
    pc = [(r["pairs"], r["avg_pair_cost"]) for r in rows
          if r["avg_pair_cost"] is not None and r["pairs"] > 0]
    pw = sum(p for p, _ in pc)
    H = sum(r["hours"] for r in rows)
    return {
        "markets": len(rows),
        "market_hours": round(H, 3),
        "markets_with_fills": sum(1 for r in rows if r["maker_fills"] or
                                  r["atc"]["filled"]),
        "maker_fills": sum(r["maker_fills"] for r in rows),
        "maker_contracts": round(sum(r["maker_contracts"] for r in rows), 4),
        "taker_completions_sent": sum(r["atc"]["sent"] for r in rows),
        "taker_completions_filled": sum(r["atc"]["filled"] for r in rows),
        "taker_completion_contracts": round(sum(r["atc"]["contracts"]
                                                for r in rows), 4),
        "taker_declined_pair_cap_passes": sum(r["atc"]["declined_fee"]
                                              for r in rows),
        "taker_declined_fee_only_passes": sum(r["atc"]["declined_fee_only"]
                                              for r in rows),
        "taker_declined_pause_passes": sum(r["atc"]["declined_pause"]
                                           for r in rows),
        "pairs": round(sum(r["pairs"] for r in rows), 4),
        "avg_pair_cost_weighted": None if pw <= 0 else
        round(sum(p * c for p, c in pc) / pw, 4),
        "fees_usd": round(sum(r["fees"] for r in rows), 4),
        "residual_contracts": round(sum(r["residual_contracts"]
                                        for r in rows), 4),
        "residual_cost_usd": round(sum(r["residual_cost_usd"]
                                       for r in rows), 4),
        "markets_with_residual": sum(1 for r in rows
                                     if r["residual_contracts"] > 0),
        "settled_net_usd": round(sum(r["trade_pnl"] for r in rows), 4),
        "net_per_mh": round(sum(r["trade_pnl"] for r in rows) / H, 5)
        if H else None,
        "episodes_closed": len(ttc),
        "episodes_open_at_end": sum(r["episodes_open_at_end"] for r in rows),
        "ttc_median_s": round(statistics.median(ttc), 1) if ttc else None,
        "ttc_p75_s": round(float(np.quantile(ttc, 0.75)), 1) if ttc
        else None,
    }


def paired_diff(a, b, n=4000, seed=7):
    """Per-market B - A settled net: total and a 90% bootstrap CI."""
    da = {r["slug"]: r["trade_pnl"] for r in a if r["trade_pnl"] is not None}
    d = [b_["trade_pnl"] - da[b_["slug"]] for b_ in b
         if b_["trade_pnl"] is not None and b_["slug"] in da]
    if len(d) < 3:
        return {"n": len(d), "total": round(sum(d), 4), "ci90": None}
    x = np.array(d)
    rng = np.random.default_rng(seed)
    bs = rng.choice(x, size=(n, len(x)), replace=True).sum(axis=1)
    return {"n": len(d), "total": round(float(x.sum()), 4),
            "nonzero_markets": int((np.abs(x) > 1e-9).sum()),
            "ci90": [round(float(np.quantile(bs, 0.05)), 4),
                     round(float(np.quantile(bs, 0.95)), 4)]}


KEYS = ("slug", "hours", "settle", "maker_fills", "maker_contracts", "pairs",
        "avg_pair_cost", "fees", "residual_contracts", "residual_cost_usd",
        "trade_pnl", "episodes_closed", "episodes_open_at_end",
        "open_episode_age_s", "ttc_s", "atc", "worst_unmatched_usd", "pos")


def _tapes():
    """ATP_S unset: the committed copies of the recorded tapes (tapes/,
    byte-identical to the scratch recordings once decompressed) are
    unpacked to a temporary directory and used."""
    if sim.S:
        return
    import gzip
    import shutil
    import tempfile
    src = os.path.join(HERE, "tapes")
    tmp = tempfile.mkdtemp(prefix="rc1_tapes_")
    fr = os.path.join(tmp, "rec_tennis", "frames")
    os.makedirs(fr)
    fsrc = os.path.join(src, "rec_tennis", "frames")
    for fn in sorted(os.listdir(fsrc)):
        with gzip.open(os.path.join(fsrc, fn), "rb") as a, \
                open(os.path.join(fr, fn[:-3]), "wb") as b:
            shutil.copyfileobj(a, b)
    shutil.copytree(os.path.join(src, "eecap"), os.path.join(tmp, "eecap"))
    sim.S = tmp


def main():
    _tapes()
    st = sim.settlements()
    sets = {"FIT_29Nov": sim.load_fit(), "TEST_2Dec": sim.load_test()}
    out = {"label": "SIMULATED from recorded books; nothing filled; nothing "
                    "realized; settled = venue settlementPx of the tape's "
                    "markets applied to simulated inventory",
           "harness": "sim.py (atp_hybrid_20261203 @ 1beac1765, unchanged) "
                      "+ completion_cmp.py",
           "results": {}}
    variants = [("volon", sim.PV, 0.2, sets), ("voloff", sim.P0, 0.2, sets),
                # size sensitivity (not the candidate): clip 1 contract
                ("voloff_clip1", sim.P0, 1.0,
                 {"FIT_29Nov": sets["FIT_29Nov"]})]
    for vol, pz, clip, use in variants:
        c = sim.cfg("A_fav_simple_" + vol, clip=clip, **pz)
        for nm, data in use.items():
            a = run_cfg(c, data, st, False)
            b = run_cfg(c, data, st, True)
            key = "%s_%s" % (vol, nm)
            out["results"][key] = {
                "A_maker_only": {"total": totals(a),
                                 "per_market": [{k: r[k] for k in KEYS}
                                                for r in a]},
                "B_adaptive": {"total": totals(b),
                               "per_market": [{k: r[k] for k in KEYS}
                                              for r in b]},
                "B_minus_A_settled_net": paired_diff(a, b)}
            print(key, "A", json.dumps(totals(a)))
            print(key, "B", json.dumps(totals(b)))
            print(key, "B-A", json.dumps(paired_diff(a, b)))
            sys.stdout.flush()
    fn = os.environ.get("RC1_OUT") or os.path.join(HERE, "result.json")
    json.dump(out, open(fn, "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
