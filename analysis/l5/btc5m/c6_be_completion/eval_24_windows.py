"""C6 break-even completion: counterfactual over all 24 Campaign 4 windows (13:00-15:00Z, 2026-12-13).

Labels: own-oracle settlement arithmetic on venue-confirmed fills, PENDING; counterfactual fills are MODELED,
not fills; nothing here is realized P&L. No ids are read or printed.

Two kinds of window:

ONE-SIDED (1325 1335 1350 1355 1400 1415 1435): the recorder tape (UP-quoted prints) and ~6/s top-of-book
snapshots exist (c4/os7). Event simulation of the real executor sequence:
  * the first post-fill step finds the old partner resting -> cancel by exact id; the BE order is placed on
    the NEXT step (cancel-confirmed-before-replace) and is live RTT later;
  * every later step recomputes px = min(BE_cap, light_ask - 0.01); a changed px cancels (old order still
    live for CXL_S, then none) and places on the following step;
  * queue: px above the light bid -> 0 ahead; px == light bid -> the displayed size at the bid at arrival
    (x QMULT); px below the bid -> only prints strictly through count;
  * fill: a print strictly through px, or prints AT px exceeding the queue ahead (prints AT ignored in the
    pessimistic case).

PAIRED (the other 17): no tape or book is held locally for them (fetching it needs live log access, which
this offline task does not use). The actual completion leg filled at c, dt seconds after the first leg h.
Under BE the old partner is cancelled at the first step after the fill unless it fills first:
  P(cancel) = clip((dt - CXL_S) / STEP_S, 0, 1)  (step phase uniform over one cadence);
the replacement is then the BE quote min(1 - h, light_ask - 0.01). Right after a maker fill of h at the bid,
light_ask >= 1 - h, so the quote sits at 1 - h (pessimistic) or 1 - h - 0.01 (central): top of book, ahead of
the price path that later reached c, so it is filled first with P_FILL. Sacrifice = qty x (BE_px - c).
Later accumulation is assumed unchanged (not modelled).

usage: python -I eval_24_windows.py <os7_dir> <c4_window_fills.json>
"""
import json
import os
import sys
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import replay_be_completion as R  # noqa: E402

STEP_S = 5.3
CASES = {
    "central": {"RTT": 1.0, "CXL_S": 0.5, "QMULT": D(1), "AT": True, "P_FILL": 0.9, "BE_OFF": D("0.01")},
    "pessimistic": {"RTT": 2.0, "CXL_S": 1.0, "QMULT": D(2), "AT": False, "P_FILL": 1.0, "BE_OFF": D("0")},
}
ONE_SIDED = ("1325", "1335", "1350", "1355", "1400", "1415", "1435")


def sod(hms):
    h, m, s = hms.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def load_book(path):
    out = []
    for ln in open(path):
        f = ln.split("\t")
        if len(f) >= 5 and f[5].strip() == "OK":
            out.append((float(f[0]) % 86400, D(f[1]), D(f[2]), D(f[3]), D(f[4])))
    return out


def light_bid_size(book, ts, lt):
    row = None
    for r in book:
        if r[0] <= ts:
            row = r
        else:
            break
    if row is None:
        return None, None
    _, b, a, bs, as_ = row
    return (b, bs) if lt == "UP" else (1 - a, as_)


def sim_one_sided(d, win, h, net, c):
    rows = R.replay(d, win)
    trades = R.load_trades("%s/tr_%s.tsv" % (d, win))
    book = load_book("%s/ld_%s.tsv" % (d, win))
    if not rows:
        return None
    lt = rows[0]["light"]
    steps = [(sod(r["time"]), D(r["be_px"])) for r in rows]
    order = None             # (px, live_from, live_until, queue)
    placed = []
    pending_place = False    # first step cancels the old partner
    for k, (ts, tgt) in enumerate(steps):
        if k == 0:
            pending_place = True
            continue
        if order is not None and order[0] != tgt:
            placed.append((order[0], order[1], ts + c["CXL_S"], order[3]))
            order = None
            continue                                  # replace on the next step
        if order is None:
            lf = ts + c["RTT"]
            lb, ls = light_bid_size(book, lf, lt)
            if lb is None or tgt > lb:
                q = D(0)
            elif tgt == lb:
                q = ls * c["QMULT"]
            else:
                q = None                              # below the bid: through-prints only
            order = (tgt, lf, None, q)
            pending_place = False
    if order is not None:
        placed.append((order[0], order[1], steps[-1][0] + STEP_S, order[3]))
    for px, a, b, q in placed:
        rem = q
        for tt, p, sz in trades:
            if not (a <= tt < b):
                continue
            lp = p if lt == "UP" else 1 - p
            if lp < px:
                return {"fill_px": px, "fill_t": tt, "how": "THROUGH"}
            if lp == px and c["AT"] and rem is not None:
                rem -= sz
                if rem < 0:
                    return {"fill_px": px, "fill_t": tt, "how": "AT_QUEUE_CLEARED"}
    return None


def hms(t):
    t = float(t)
    return "%02d:%02d:%04.1f" % (t // 3600, t % 3600 // 60, t % 60)


def main(d, fills_path):
    W = json.load(open(fills_path))["windows"]
    res = {}
    for name, c in CASES.items():
        tab, tot_rec, tot_sac = [], D(0), D(0)
        for w in sorted(W):
            info = W[w]
            f = info["fills"]
            net = D(str(info["net_own_oracle"]))
            first = f[0]
            h, hq = D(str(first["px"])), D(str(first["qty"]))
            win = w[:4]
            if win in ONE_SIDED:
                sim = sim_one_sided(d, win, h, net, c)
                if sim is None:
                    tab.append((w, "one-sided", str(net), "-", "no fill", "0", "0", "0"))
                    continue
                new = hq * (1 - h - sim["fill_px"])
                delta = new - net
                tot_rec += delta
                tab.append((w, "one-sided", str(net), "%s @%s" % (sim["fill_px"], hms(sim["fill_t"])), sim["how"],
                            str(delta.quantize(D("0.0001"))), "0", str(delta.quantize(D("0.0001")))))
            else:
                comp = next(x for x in f if x["side"] != first["side"] and x["qty"] >= 0.5)
                cpx = D(str(comp["px"]))
                dt = sod(comp["fill_t"]) - sod(first["fill_t"])
                p_c = max(0.0, min(1.0, (dt - c["CXL_S"]) / STEP_S))
                be_px = 1 - h - c["BE_OFF"]
                sac = D(str(p_c * c["P_FILL"])) * hq * (be_px - cpx)
                tot_sac += sac
                tab.append((w, "paired", str(net), "BE %s vs actual %s (dt %.1fs, P_cancel %.2f)"
                            % (be_px, cpx, dt, p_c), "modeled", "0", str((-sac).quantize(D("0.0001"))),
                            str((-sac).quantize(D("0.0001")))))
        res[name] = (tab, tot_rec, tot_sac)
    for name, (tab, rec, sac) in res.items():
        print("## case: %s %s" % (name, json.dumps({k: str(v) for k, v in CASES[name].items()})))
        print("window\tkind\tactual_net\tBE_fill_or_assumption\thow\tloss_recovered\tprofit_sacrificed\tnet_delta")
        for r in tab:
            print("\t".join(r))
        print("TOTAL\t\t\t\t\t%s\t%s\t%s" % (rec.quantize(D("0.0001")), (-sac).quantize(D("0.0001")),
                                            (rec - sac).quantize(D("0.0001"))))
        print()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
