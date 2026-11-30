"""Fill-hazard and markout calibration for the Grok decision step (30 Nov).

OFFLINE / THEORETICAL. Hypothetical maker bids are placed on recorded US
books (two-venue recorder tapes, 3 s frames) at 0..3 ticks behind the
touch, sizes 1/2/5/10, and followed for up to 600 s. A bid FILLS when the
opposite side trades through it (ask < px), or -- conservatively, data only
-- when traded volume while it is at the touch exceeds the displayed size
ahead of it plus its own size. Volume is credited to the bid side only in
the measured share of volume increments in which that side's touch size
fell (not 50/50). No cancellation ahead of us is ever credited.

Survival fit: per bin a constant hazard lambda = fills / exposure seconds
(censored at 600 s, a recording hole > 60 s, a non-open state or the end of
the tape), shrunk toward its tick-depth marginal with 3,600 pseudo-seconds.
Bins: ticks from touch (0,1,2,3) x queue-to-flow ratio
x = (displayed size ahead + our size) / (traded shares over the previous
300 s + 1), edges 1, 10, 100.

Markout: fair of our side (international mid, aligned) 60 s after the
modelled fill minus the price, mean per tick bin (cents).

    python3 analysis/l5/sports/grok/calibrate_fill.py CAL   # 21 Nov -> json
    python3 analysis/l5/sports/grok/calibrate_fill.py CHECK # 28 Nov check
"""
import bisect, json, math, sys
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/throughput')
import common as C  # noqa: E402
from src import pmus_directional_backtest as B  # noqa: E402

CAL_TAPE = ["analysis/l5/sports_wallets/"
            "cross_venue_20261121_2218_0015_sizes.jsonl.gz"]
CHK_TAPE = ["analysis/l5/sports_wallets/"
            "cross_venue_20261128_1328_2255_depth.jsonl.gz"]
OUT = "analysis/l5/sports/grok/fill_calibration_21nov.json"
H_MAX, GAP, EVERY, SHRINK_S = 600.0, 60.0, 10, 3600.0
KS, QTYS, XEDGES = (0, 1, 2, 3), (1, 2, 5, 10), (1.0, 10.0, 100.0)


def xbin(x):
    return bisect.bisect_right(XEDGES, x)


def tick_of(f):
    lv = f.get("bl") or []
    if len(lv) >= 2:
        return round(abs(float(lv[0][0]) - float(lv[1][0])), 4) or 0.01
    return 0.01


def side_book(f, side):
    """best bid of `side`, the opposite ask, displayed levels as
    [(px of side, qty)]"""
    if side == "YES":
        return float(f["yes_bid"]), float(f["yes_ask"]), \
            [(float(p), float(q)) for p, q in (f.get("bl") or [])]
    return 1 - float(f["yes_ask"]), 1 - float(f["yes_bid"]), \
        [(1 - float(p), float(q)) for p, q in (f.get("al") or [])]


def level(lv, px, best):
    if px > best + 1e-9:
        return 0.0
    for p, q in lv:
        if abs(p - px) < 1e-6:
            return q
    return None


def bid_share(fr):
    """share of volume increments that hit each side's bids (that side's
    touch size fell, the other's did not)"""
    hit = {"YES": 0.0, "NO": 0.0}
    for v in fr.values():
        for a, b in zip(v, v[1:]):
            if a.get("vol") is None or b.get("vol") is None:
                continue
            dv = b["vol"] - a["vol"]
            if dv <= 0 or a["yes_bid"] != b["yes_bid"] or \
                    a["yes_ask"] != b["yes_ask"]:
                continue
            dy = (b.get("bid_q") or 0) < (a.get("bid_q") or 0)
            dn = (b.get("ask_q") or 0) < (a.get("ask_q") or 0)
            if dy != dn:
                hit["YES" if dy else "NO"] += dv
    tot = hit["YES"] + hit["NO"]
    return {s: (hit[s] / tot if tot else 0.0) for s in hit}


def fair(f, flip):
    if f["ib"] is None or f["ia"] is None or f["ia"] <= f["ib"]:
        return None
    m = float(f["ib"] + f["ia"]) / 2
    return 1 - m if flip else m


def simulate(fr, meta, share):
    obs = []
    for slug, v in fr.items():
        flip = meta.get(slug, {}).get("flip")
        if flip is None:
            continue
        ts = [f["t"] for f in v]
        for i in range(0, len(v), EVERY):
            f0 = v[i]
            if f0.get("state") not in (None, "MARKET_STATE_OPEN") or \
                    f0["yes_ask"] <= f0["yes_bid"] or not f0.get("bl") or \
                    f0.get("vol") is None:
                continue
            tk = tick_of(f0)
            j0 = bisect.bisect_left(ts, f0["t"] - 300)
            flow = f0["vol"] - (v[j0].get("vol") or f0["vol"])
            for side in ("YES", "NO"):
                best0, _a, lv0 = side_book(f0, side)
                for k in KS:
                    px = round(best0 - k * tk, 4)
                    if px <= 0:
                        continue
                    ahead0 = level(lv0, px, best0)
                    if ahead0 is None:
                        continue
                    for q in QTYS:
                        front, filled, t_end, prev, vprev = \
                            ahead0, None, f0["t"], f0, f0["vol"]
                        for f in v[i + 1:]:
                            if f["t"] - f0["t"] > H_MAX or \
                                    f["t"] - prev["t"] > GAP or \
                                    f.get("state") not in (
                                        None, "MARKET_STATE_OPEN"):
                                break
                            t_end = f["t"]
                            best, ask, lv = side_book(f, side)
                            dv = max(0.0, (f.get("vol") or vprev) - vprev)
                            vprev = f.get("vol") or vprev
                            if ask < px - 1e-9:
                                filled = f["t"]
                                break
                            if px >= best - 1e-9:
                                front -= dv * share[side]
                                lq = level(lv, px, best)
                                if lq is not None:
                                    front = min(front, lq)
                                if front <= -q:
                                    filled = f["t"]
                                    break
                            prev = f
                        dur = (filled or t_end) - f0["t"]
                        mo = None
                        if filled is not None:
                            j = bisect.bisect_left(ts, filled + 60)
                            if j < len(v):
                                fs = fair(v[j], flip)
                                if fs is not None:
                                    fs = fs if side == "YES" else 1 - fs
                                    mo = (fs - px) * 100
                        obs.append({"k": k, "q": q,
                                    "x": (ahead0 + q) / (flow + 1),
                                    "dur": dur, "fill": filled is not None,
                                    "mo": mo})
    return obs


def fit(obs):
    out = {"marginal": {}, "bins": {}, "markout_c": {}}
    for k in KS:
        ok = [o for o in obs if o["k"] == k]
        e = sum(o["dur"] for o in ok)
        n = sum(o["fill"] for o in ok)
        lam_k = n / e if e else 0.0
        out["marginal"][str(k)] = {"fills": n, "exposure_s": round(e, 1),
                                   "hazard_per_s": lam_k}
        for b in range(len(XEDGES) + 1):
            bo = [o for o in ok if xbin(o["x"]) == b]
            eb = sum(o["dur"] for o in bo)
            nb = sum(o["fill"] for o in bo)
            out["bins"]["%d/%d" % (k, b)] = {
                "fills": nb, "exposure_s": round(eb, 1), "n": len(bo),
                "hazard_per_s": (nb + lam_k * SHRINK_S) / (eb + SHRINK_S)}
        mo = [o["mo"] for o in ok if o["mo"] is not None]
        out["markout_c"][str(k)] = {
            "n": len(mo), "mean": (sum(mo) / len(mo)) if mo else None,
            "se": (math.sqrt(sum((m - sum(mo) / len(mo)) ** 2 for m in mo)
                             / (len(mo) - 1) / len(mo))
                   if len(mo) > 1 else None)}
    return out


def predict(cal, k, x, T):
    lam = cal["bins"]["%d/%d" % (min(k, 3), xbin(x))]["hazard_per_s"]
    return 1 - math.exp(-lam * T)


def main(mode):
    tape = CAL_TAPE if mode == "CAL" else CHK_TAPE
    mp = ("analysis/l5/sports/directional/market_meta_20261121.json"
          if mode == "CAL" else
          "analysis/l5/sports/directional/market_meta_20261128.json")
    fr = B.load_cross_venue(tape)
    fr = {s: f for s, f in fr.items() if C.sport(s) in C.SPORTS}
    meta = json.loads(open(mp).read())
    for s, f in fr.items():
        al = B.align_intl(f)
        meta.setdefault(s, {})["flip"] = None if al is None else (not al)
    share = bid_share(fr)
    obs = simulate(fr, meta, share)
    if mode == "CAL":
        cal = fit(obs)
        cal.update({
            "label": "OFFLINE THEORETICAL calibration; never realized",
            "tape": tape, "bid_share_of_volume": share,
            "x_edges": list(XEDGES), "shrink_pseudo_s": SHRINK_S,
            "horizon_s": H_MAX, "n_obs": len(obs),
            # observed production (analysis/l5/sports/SCALING_20261129.md,
            # campaigns 87/89): 10 fills from 192 orders, 1.5 fills per
            # slot-hour in play; opening markouts live -2.5c, pregame -1.35c
            "production_observed": {
                "fills_per_order": 10 / 192, "fills_per_slot_hour": 1.5,
                "markout_open_live_c": -2.5,
                "markout_open_pregame_c": -1.35,
                "source": "analysis/l5/sports/SCALING_20261129.md"}})
        json.dump(cal, open(OUT, "w"), indent=1)
        print(json.dumps({k: cal[k] for k in ("marginal", "markout_c",
                                                "bid_share_of_volume",
                                                "n_obs")}, indent=1))
        return
    cal = json.load(open(OUT))
    for T in (60.0, 300.0, 600.0):
        rows = {}
        for k in KS:
            ok = [o for o in obs if o["k"] == k]
            pr = [predict(cal, k, o["x"], T) for o in ok]
            ac = [1.0 if (o["fill"] and o["dur"] <= T) else 0.0 for o in ok]
            # only observations followed for T (or filled before)
            idx = [i for i, o in enumerate(ok) if o["dur"] >= T or o["fill"]]
            p = sum(pr[i] for i in idx) / max(1, len(idx))
            a = sum(ac[i] for i in idx) / max(1, len(idx))
            br = sum((pr[i] - ac[i]) ** 2 for i in idx) / max(1, len(idx))
            rows[k] = {"n": len(idx), "pred": round(p, 4),
                       "actual": round(a, 4), "brier": round(br, 4)}
        print("T=%ds" % T, json.dumps(rows))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "CAL")
