"""R2 stop condition O6, from the lane's STEP log alone.

DEFINITION. At a step k where the position is locked (inventory guarantee
f_k = min(UP wins, DOWN wins) > 0) the controller certifies, at every fill
state, every order it LEAVES WORKING: resting and not cancel-sent, its own
new places included. Under lock preserve it certifies them to the floor
tf_k = f_k. So between decision k and decision k+1:

    min outcome of (inventory at k + fills of orders working after k) >= tf_k

O6 VIOLATION = that inequality fails. It is a controller bug: disarm.

NOT O6 (reported as LEAKAGE, with its cause):
* CANCEL_RACE   - a fill a cancel's re-read found (STEP `cancel_fills`, or
                  a step whose places were withheld as stale): it happened
                  after the step decided to cancel that order;
* PENDING_CANCEL - a fill of an order whose cancel was sent at an earlier
                  step (still in flight);
* PRE_LOCK      - fills before the first locked decision: nothing was
                  certified yet;
* UNMANAGED     - a fill of an order this lane never placed (the
                  watchdog's stop, not the controller's).

An order placed BEFORE the lock is the controller's responsibility once a
locked step leaves it working (it re-certifies every resting order each
step), and is checked like any other. It is never O6 if it filled before
that step, or after the step cancelled it.

Floors. With the R2 log (sizing.unified_lock present) f_k and tf_k are the
controller's own logged values, fees included, and the fill attribution is
exact. Without it (R1 and earlier) f_k is rebuilt from booked fills, fees
excluded, and tf_k = f_k - dip (live rule) or f_k (what preserve would
have certified): a counterfactual for validation only.

Lock-and-grow A/B (candidate 3e261e46e, LOCK_PRESERVE=ALTERNATE, M = 0.01):
--floor lockgrow takes the arm from the market slug exactly as the candidate
does (5-minute index since 00:00Z, odd -> B) and certifies
tf_k = f_k when arm B and f_k >= M, else f_k - dip (arm A, and arm B below
M, are the live rule). This is the pre-registered A/B acceptance check.

Usage:
    python3 scripts/l5_btc5m_eval/o6_check.py LOG [LOG...] [--floor logged|live|preserve|lockgrow]
LOG is a Railway log export (jsonl or .gz, lines {"message": "L5_BTC5M_STEP {...}"}).
"""
import collections
import gzip
import json
import sys
from decimal import Decimal as D

EPS = D("0.000000001")
STALE = "DECISION_STALE_FILL_DURING_CANCEL"
LOCK_MIN = D("0.01")          # frozen for the lock-and-grow experiment


def lock_grow_arm(market):
    """The candidate's slug-parity arm: 'B' (odd index) / 'A' (even, or
    unparseable: the control)."""
    try:
        hhmm = str(market).rsplit("-", 1)[-1]
        if not hhmm.lower().endswith("z") or len(hhmm) != 5:
            return "A"
        idx = (int(hhmm[:2]) * 60 + int(hhmm[2:4])) // 5
    except (ValueError, TypeError):
        return "A"
    return "B" if idx % 2 else "A"


def _d(x):
    return D(str(x))


def _outcomes(q, c):
    return q["UP"] - c, q["DOWN"] - c


def normalize(step):
    """One STEP log dict -> the fields O6 needs."""
    lock = ((step.get("sizing") or {}).get("unified_lock")
            if isinstance(step.get("sizing"), dict) else None)
    stale = any(isinstance(r, dict) and r.get("reason") == STALE
                for r in step.get("refused") or ())
    canc = []
    for x in step.get("cancelled") or ():
        canc.append(x[-1] if isinstance(x, (list, tuple)) else x)
    return {"market": step.get("market"), "utc": step.get("utc"),
            "t": step.get("t_in_window_s"),
            "placed": [(p[0], _d(p[1]), _d(p[2]), p[3])
                       for p in step.get("placed") or () if len(p) >= 4],
            "cancelled": canc,
            "fills": [(f[0], _d(f[1]), _d(f[2]), f[3])
                      for f in step.get("fills") or () if len(f) >= 4],
            "cancel_fills": ({k: _d(v) for k, v in
                              (step.get("cancel_fills") or {}).items()}
                             if step.get("cancel_fills") is not None else None),
            "stale": stale,
            "lock": lock if isinstance(lock, dict) else None}


def _split_race(s):
    """(pre-decision fills, post-decision race fills) of one step."""
    pre, race = list(s["fills"]), []
    if s["cancel_fills"] is not None:
        want = dict(s["cancel_fills"])
        #: the cancel re-reads book AFTER the poll: take from the end
        for f in reversed(list(pre)):
            q = want.get(f[3])
            if q is not None and q > 0 and f[1] <= q:
                pre.remove(f)
                race.append(f)
                want[f[3]] = q - f[1]
    elif s["stale"]:
        cx = set(s["cancelled"])
        race = [f for f in pre if f[3] in cx]
        pre = [f for f in pre if f[3] not in cx]
    return pre, race


def check_window(steps, floor="logged", dip=D("0.02"), arm=None):
    """steps: normalized STEP dicts of ONE window, in order. Returns
    {"intervals": [...], "violations": [...], "leakage": [...]}"""
    q = {"UP": D(0), "DOWN": D(0)}
    c = D(0)
    orders = {}            # oid -> {side, price, qty, filled, cancel_sent, placed_locked}
    working = set()
    prev = None            # (f, tf, locked, UP_k, DN_k, working snapshot)
    out = {"intervals": [], "violations": [], "leakage": []}
    carry_race = []
    for k, s in enumerate(steps):
        pre, race = _split_race(s)
        interval = carry_race + pre
        #: book the interval's fills
        before_q, before_c = dict(q), c
        for side, qty, px, oid in interval:
            q[side] += qty
            c += qty * px
            if oid in orders:
                orders[oid]["filled"] += qty
        lk = s["lock"]
        if floor == "logged" and lk is not None and lk.get("floor") is not None:
            f_k = _d(lk["floor"])
            locked_k = bool(lk.get("locked")) and lk.get("on", True) is not False
            tf_k = _d(lk["trajectory_floor"]) if lk.get(
                "trajectory_floor") is not None else f_k
            src = "LOGGED"
        else:
            f_k = min(_outcomes(q, c))
            locked_k = f_k > 0
            if floor == "live":
                tf_k = f_k - dip
            elif floor == "lockgrow":
                tf_k = f_k if (arm == "B" and f_k >= LOCK_MIN - EPS) else f_k - dip
            else:
                tf_k = f_k
            src = "RECON"
        if prev is not None and prev["locked"]:
            cert = [f for f in interval if f[3] in prev["working"]
                    and f not in carry_race]
            unc = [f for f in interval if f not in cert]
            if not unc and src == "LOGGED":
                g_cert = f_k
            else:
                up, dn = prev["UP"], prev["DN"]
                for side, qty, px, oid in cert:
                    up -= qty * px
                    dn -= qty * px
                    if side == "UP":
                        up += qty
                    else:
                        dn += qty
                g_cert = min(up, dn)
            row = {"k": k, "t": s["t"], "utc": s["utc"], "tf_prev": prev["tf"],
                   "f_now": f_k, "g_cert": g_cert, "src": src,
                   "certified_fills": len(cert), "uncertified": len(unc)}
            out["intervals"].append(row)
            if g_cert < prev["tf"] - EPS:
                out["violations"].append(dict(row, fills=[
                    (f[0], str(f[1]), str(f[2]), f[3]) for f in cert]))
            elif f_k < prev["tf"] - EPS:
                causes = collections.Counter()
                for f in unc:
                    o = orders.get(f[3])
                    if o is None:
                        causes["UNMANAGED"] += 1
                    elif f in carry_race:
                        causes["CANCEL_RACE" + (
                            "" if o["placed_locked"] else ":PRE_LOCK_ORDER")] += 1
                    else:
                        causes["PENDING_CANCEL" + (
                            "" if o["placed_locked"] else ":PRE_LOCK_ORDER")] += 1
                out["leakage"].append(dict(row, causes=dict(causes),
                                           drop=str(prev["tf"] - f_k)))
        #: this step's actions, in the executor's order: cancels then places
        for oid in s["cancelled"]:
            if oid in orders:
                orders[oid]["cancel_sent"] = True
            working.discard(oid)
        for side, px, qty, oid in s["placed"]:
            orders[oid] = {"side": side, "price": px, "qty": qty,
                           "filled": D(0), "cancel_sent": False,
                           "placed_locked": locked_k}
            working.add(oid)
        for oid in list(working):
            o = orders.get(oid)
            if o is not None and o["filled"] >= o["qty"]:
                working.discard(oid)
        #: outcomes at THIS decision (fees included when logged): the
        #: UP-minus-DOWN difference is fee-free, so split f_k by it
        d = q["UP"] - q["DOWN"]
        prev = {"locked": locked_k, "tf": tf_k, "working": set(working),
                "UP": f_k + (d if d > 0 else D(0)),
                "DN": f_k + (-d if d < 0 else D(0))}
        carry_race = race          # booked with the next interval
    return out


def steps_from_logs(paths):
    by = collections.defaultdict(list)
    for p in paths:
        op = gzip.open if p.endswith(".gz") else open
        with op(p, "rt") as fh:
            for line in fh:
                try:
                    m = json.loads(line).get("message", "")
                except ValueError:
                    continue
                if m.startswith("L5_BTC5M_STEP "):
                    d = json.loads(m[len("L5_BTC5M_STEP "):])
                    by[d.get("market")].append(normalize(d))
    for k in by:
        by[k].sort(key=lambda s: s["utc"] or "")
    return by


def main(argv):
    floor = "logged"
    if "--floor" in argv:
        i = argv.index("--floor")
        floor = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    by = steps_from_logs(argv)
    tot = collections.Counter()
    lk = collections.Counter()
    for mkt in sorted(by):
        r = check_window(by[mkt], floor=floor, arm=lock_grow_arm(mkt))
        tot["windows"] += 1
        tot["locked_intervals"] += len(r["intervals"])
        tot["violations"] += len(r["violations"])
        tot["leakage"] += len(r["leakage"])
        for x in r["leakage"]:
            lk.update(x["causes"])
        if r["violations"]:
            print("O6", mkt, [(v["t"], str(v["tf_prev"]), str(v["g_cert"]))
                              for v in r["violations"]][:5])
    print("floor=%s" % floor, dict(tot), "leakage causes", dict(lk))
    return 1 if tot["violations"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
