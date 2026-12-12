"""Two-sided early acquisition + divergence accumulation (variants B/C/D). OFFLINE, SIMULATED.

Same tape and fill model as sim.py (touch-through by one tick, qshare partial fills, latency on
place and cancel, maker fee 0, no rebate/reward).  Opening: maker bids on BOTH sides at the last
print at t_open, q0 each, cancelled after open_wait s (the sim lets both opening bids rest at once;
the live one-order rule would serialize them -- caveat).  After the opening window, at most ONE
accumulation order rests.  The payoff vector (pay_U, pay_D) = (qU - cost, qD - cost) is computed
every second; the reserved floor also charges the outstanding order at its worst case.

  B  unrestricted: add q_add on side s when last[s] <= avg_s - swing (s cheap vs its own lots),
     within cap_usd total cost.
  C  profit-protected: as B, but an add is sized so the reserved floor after fill stays >=
     established floor hw = max reserved floor reached so far (never drops), and only once hw > 0
     unless the add itself raises the floor.
  D  adaptive retention: budget = floor - retain * hw (hw > 0), size additionally scaled by time
     remaining (q_add * (300 - t) / 300); floor-raising adds always allowed.
"""
from collections import defaultdict
TICK = 0.01
OPP = {"U": "D", "D": "U"}


def run(win, pol, idx, lat=2, qshare=0.5):
    sec = win.get("_sec")
    if sec is None:
        sec = defaultdict(list)
        for t, tok, px, sz, _ in win["trades"]:
            sec[t].append((tok, px, sz))
        win["_sec"] = sec
    var = pol["variant"]
    t_open, wait, q0 = pol.get("open_t", 5), pol.get("open_wait", 60), pol.get("q0", 10.0)
    swing, q_add, cap = pol.get("swing", 0.10), pol.get("q_add", 5.0), pol.get("cap_usd", 20.0)
    retain = pol.get("retain", 0.5)
    last = {"U": None, "D": None}
    q = {"U": 0.0, "D": 0.0}; c = {"U": 0.0, "D": 0.0}
    orders = []
    opened = False
    hw = None
    floor_path = []
    adds = []
    lead0 = None; reversals = 0; lead = None
    pmin = {"U": 1.0, "D": 1.0}; pmax = {"U": 0.0, "D": 0.0}; split0 = None
    open_fill_t = {}
    oq = {"U": 0.0, "D": 0.0}; oc = {"U": 0.0, "D": 0.0}

    def floor_res(extra=None):
        cost = c["U"] + c["D"]
        base = min(q["U"] - cost, q["D"] - cost)
        f = base
        for o in orders + ([extra] if extra else []):
            if o["kind"] == "OPEN":
                continue
            qq = dict(q); qq[o["tok"]] += o["rem"]
            cc = cost + o["rem"] * o["px"]
            f = min(f, min(qq["U"] - cc, qq["D"] - cc))
        return f

    for t in range(300):
        for tok, px, sz in sec.get(t, ()):
            for o in orders:
                if tok == o["tok"] and t >= o["act"] and (o["cx"] is None or t < o["cx"]) \
                        and px <= o["px"] - TICK + 1e-9 and o["rem"] > 1e-9:
                    f = min(o["rem"], qshare * sz)
                    o["rem"] -= f; q[tok] += f; c[tok] += f * o["px"]
                    if o["kind"] == "OPEN":
                        open_fill_t.setdefault(tok, t)
                        oq[tok] += f; oc[tok] += f * o["px"]
                    else:
                        if not adds or adds[-1][1] != tok or adds[-1][0] != o["id"]:
                            adds.append((o["id"], tok, t))
            last[tok] = px
        orders = [o for o in orders if o["rem"] > 1e-9 and not (o["cx"] is not None and t >= o["cx"])]
        if last["U"] is None or last["D"] is None:
            continue
        ld = "U" if last["U"] > last["D"] else "D"
        if opened:
            for z in ("U", "D"):
                pmin[z] = min(pmin[z], last[z]); pmax[z] = max(pmax[z], last[z])
        if lead is not None and ld != lead and t > t_open:
            reversals += 1
        lead = ld
        if q["U"] + q["D"] > 0:
            fr = floor_res()
            floor_path.append(fr)
            if var != "B" and (hw is None or fr > hw):
                hw = fr
        if not opened:
            if t >= t_open:
                split0 = last["U"] / (last["U"] + last["D"])
                for s in ("U", "D"):
                    orders.append(dict(tok=s, px=round(last[s] - pol.get("open_off", 0) * TICK, 2), rem=q0, act=t + lat, cx=t + wait, kind="OPEN", id=("O", s)))
                opened = True
            continue
        if t < t_open + wait or t > pol.get("last_add", 285):
            continue
        if q["U"] + q["D"] <= 0:
            continue
        cost = c["U"] + c["D"]
        cand = None
        for s in ("U", "D"):
            if q[s] <= 0:
                # a missing leg: buy it when cheap relative to the other's avg (discounted completion)
                if last[s] + c[OPP[s]] / q[OPP[s]] <= 1 - swing:
                    cand = (s, round(last[s], 2)); break
                continue
            if last[s] <= c[s] / q[s] - swing:
                if cand is None or last[s] < cand[1]:
                    cand = (s, round(last[s], 2))
        if cand is None or cand[1] < TICK:
            for o in orders:
                if o["kind"] == "ADD" and o["cx"] is None and t - o["t0"] > 20:
                    o["cx"] = t + lat
            continue
        s, px = cand
        size = q_add
        if var == "D":
            size = q_add * (300 - t) / 300.0
        size = min(size, max(0.0, (cap - cost) / px))
        trial = dict(tok=s, px=px, rem=size, kind="ADD")
        if var in ("C", "D") and size > 0:
            f0 = floor_res()
            f1 = floor_res(trial)
            if f1 < f0 - 1e-9:     # floor-lowering add
                if hw is None or hw <= 0:
                    size = 0.0
                else:
                    keep = hw if var == "C" else retain * hw
                    room = f0 - keep
                    # floor drop per share = px (worst outcome is the other side)
                    size = max(0.0, min(size, room / px)) if room > 0 else 0.0
        if var in ("F0", "PCT", "DOWN") and size > 0:
            # three explicit budgets on the reserved floor (fees 0 for maker; outstanding order reserved):
            #   F0   floor after the add >= 0 (nonnegative settlement floor)
            #   PCT  floor after >= retain * hw (hw = established reserved-floor high water, must be > 0)
            #   DOWN floor after >= -downside_usd (approved bounded downside; cap_usd still applies)
            if var == "F0":
                thr = 0.0
            elif var == "PCT":
                thr = retain * hw if (hw is not None and hw > 0) else float("inf")
            else:
                thr = -pol.get("downside_usd", 1.0)
            f0 = floor_res()

            def fl(z):
                return floor_res(dict(trial, rem=z))
            if fl(size) < thr - 1e-9 and not fl(size) > f0 + 1e-9:
                lo_, hi_ = 0.0, size
                for _ in range(30):
                    mid_ = (lo_ + hi_) / 2
                    if fl(mid_) >= thr - 1e-9 or fl(mid_) > f0 + 1e-9:
                        lo_ = mid_
                    else:
                        hi_ = mid_
                size = lo_ if (fl(lo_) >= thr - 1e-9 or fl(lo_) > f0 + 1e-9) else 0.0
        size = round(size, 2)
        if size < 0.5:
            continue
        if any(o["kind"] == "ADD" for o in orders):
            o = [o for o in orders if o["kind"] == "ADD"][0]
            if (o["tok"] != s or abs(o["px"] - px) > 1e-9) and o["cx"] is None:
                o["cx"] = t + lat
            continue
        orders.append(dict(tok=s, px=px, rem=size, act=t + lat, cx=None, kind="ADD", id=("A", t), t0=t))
    w = win["win"]
    cost = c["U"] + c["D"]
    out = dict(net=q[w] - cost, cost=cost, qU=q["U"], qD=q["D"], opened=q["U"] + q["D"] > 0,
               both_open=("U" in open_fill_t and "D" in open_fill_t), reversals=reversals,
               add_fills=len(adds), cycles=sum(1 for i in range(1, len(adds)) if adds[i][1] != adds[i - 1][1]) + (1 if adds else 0),
               floor_min=min(floor_path) if floor_path else 0.0,
               floor_end=min(q["U"] - cost, q["D"] - cost))
    m = min(q["U"], q["D"])
    if m > 0:
        out["pair_cost"] = c["U"] / q["U"] + c["D"] / q["D"]
    out["excursion"] = max(pmax[z] - pmin[z] for z in ("U", "D")) if opened else 0.0
    out["split0"] = split0
    if out["both_open"]:
        out["open_combined"] = oc["U"] / oq["U"] + oc["D"] / oq["D"]
    return out
