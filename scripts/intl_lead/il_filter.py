"""Maker acquisition filter (PREREGISTRATION.md, "Maker acquisition filter").
Hypothetical 1-share touch BUYs, as scripts/l5_sports_eval/queue_position_tape.py, on the
paired tapes, with and without intl filters. HYPOTHETICAL; markouts are not P&L.
"""
import bisect

import il_sim as S

EPS = S.EPS
HZ = (30, 60, 300)


def side_mid(m, k, side):
    b, a = S.book(m, k, side)
    return (b[0][0] + a[0][0]) / 2


def mark(m, t, side, h):
    T = m["t"]
    k = bisect.bisect_left(T, t + h)
    while k < len(T) and not m["ok"][k]:
        k += 1
    if k >= len(T) or T[k] > t + h + max(10.0, 0.5 * h):
        return None
    return side_mid(m, k, side)


def placements(m, c, phis=(0.0, 0.01, 0.02)):
    """One record per placement (fair usable at placement), for queue class c["queue"].
    The F2 cancel shares the baseline path up to its trigger, so the baseline path is
    simulated once and each phi's F2 outcome is read off it."""
    T, n = m["t"], len(m["t"])
    tick = m["tick"]
    last = {"YES": -1e18, "NO": -1e18}
    out = []
    for i in range(n):
        if not m["ok"][i]:
            continue
        t = T[i]
        f = S.fair_own(m, t)
        if f is None:
            continue
        for side in S.SIDES:
            if t - last[side] < 30.0:
                continue
            last[side] = t
            bids, asks = S.book(m, i, side)
            P = bids[0][0]
            fs = f if side == "YES" else 1 - f
            delta = fs - (bids[0][0] + asks[0][0]) / 2
            k0 = S.first_at(m, i + 1, t + c["Lp"])
            if k0 is None:
                continue

            def stop(k, P=P, side=side, t=t):
                if T[k] - t >= 300.0 - EPS:
                    return 0.0
                bb = S.book(m, k, side)[0]
                if bb and bb[0][0] >= P + 2 * tick - EPS:
                    return 0.0
                return None
            filled, ftimes, kend, _left = S.maker_rest(m, k0, side, P, 1.0, c, stop)
            fill_t = None
            if filled >= 1.0 - 1e-6:
                acc = 0.0
                for tt, q in ftimes:
                    acc += q
                    if acc >= 1.0 - 1e-6:
                        fill_t = tt
                        break
            # F2 trigger times: first later sample (from k0, up to kend) with a usable fair
            # and delta <= -phi; the cancel is effective at the first sample >= trigger + Lc
            f2 = {}
            for ph in phis:
                f2[ph] = None
            k = k0
            pend = set(phis)
            while k <= kend and pend:
                if m["ok"][k]:
                    g = S.fair_own(m, T[k])
                    if g is not None:
                        gs = g if side == "YES" else 1 - g
                        d = gs - side_mid(m, k, side)
                        for ph in list(pend):
                            if d <= -ph + EPS:
                                e = S.first_at(m, k, T[k] + c["Lc"])
                                f2[ph] = T[e] if e is not None else 1e18
                                pend.discard(ph)
                k += 1
            rec = {"tag": m["tag"], "slug": m["slug"], "fam": m["fam"], "t": t, "side": side,
                   "P": P, "delta": delta, "fill_t": fill_t,
                   "settled": None, "mo": {}, "f2_cancel_t": f2}
            if fill_t is not None:
                Ys = m["Y"] if side == "YES" else 1 - m["Y"]
                rec["settled"] = Ys - P
                for h in HZ:
                    x = mark(m, fill_t, side, h)
                    rec["mo"][h] = None if x is None else x - P
            out.append(rec)
    return out


def filled_under(rec, variant, phi):
    """Is this placement placed and filled under the variant?"""
    if variant in ("F1", "F1F2") and rec["delta"] <= -phi + EPS:
        return False, False
    if variant == "F3" and rec["delta"] < phi - EPS:
        return False, False
    if rec["fill_t"] is None:
        return True, False
    if variant in ("F2", "F1F2"):
        ct = rec["f2_cancel_t"].get(phi)
        # ct = time of the first sample at or after trigger + Lc (cancel effective); a fill
        # detected at or before that sample still counts, later fills are lost
        if ct is not None and rec["fill_t"] > ct + 1e-6:
            return True, False
    return True, True
