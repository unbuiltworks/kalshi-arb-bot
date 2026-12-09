"""Lane-tape parity for the frozen BTC5m controller (OFFLINE ONLY; sends nothing, reads no credential).

Input tape = the lane's own STEP logs (book, top sizes, p_up, schedule, BOOK_UNUSABLE, ceiling).
Fills = first venue-time recorder print at side-equivalent <= limit. Reject models: LANE (primary),
TAPE_LADDER, PRINT_ONLY, NEVER. See PREREGISTRATION.md.

usage: LT_INPUTS=<dir with lane_steps.json, code7c53/> REC=<exp40raw dir> REPULL=<repull.jsonl>
       FV_IDX=<1 s index json> FV_META=<meta json> python3 lane_tape.py
"""
import bisect, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
S = os.environ["LT_INPUTS"].rstrip("/") + "/"
os.environ.setdefault("FROZEN_CODE", S + "code7c53")
sys.path.insert(0, os.path.join(HERE, "..", "btc5m_frozen_replay"))
import frozen_replay as F  # noqa: E402

F.setup_env()
tape = F.Tape(os.environ["REC"], os.environ["REPULL"])
fv = F.Fv(os.environ["FV_IDX"], os.environ["FV_META"])
lane = json.load(open(S + "lane_steps.json"))["steps"]
rows = [json.loads(l) for l in open(os.environ["REC"] + "/rows.jsonl")]
live = [r for r in rows if "order_ref" in r]
wins = sorted({r["market"] for r in live})


class LaneTapeLane(F.Lane):
    reject_model = "LANE"
    lane_book_t, lane_book_v = [], []

    def venue_book(self, t):
        if self.reject_model == "TAPE_LADDER":
            return super().venue_book(t)
        i = bisect.bisect_right(self.lane_book_t, t + F.EPS) - 1
        if i < 0 or self.lane_book_v[i] is None:
            return None if self.reject_model == "LANE" else (0.0, 1.0)
        if self.reject_model in ("PRINT_ONLY", "NEVER"):
            return (0.0, 1.0)              # offer never crosses; NEVER also disables the print rule below
        return self.lane_book_v[i]


_orig_cp = F.Tape.crossing_print


def run(m, reject_model="LANE", lat=0.45, book="LANE", p="LANE"):
    steps = lane[m]
    ws = F.ws_of(m)
    LaneTapeLane.reject_model = reject_model
    LaneTapeLane.lane_book_t = [ws + s["t_in_window_s"] for s in steps]
    LaneTapeLane.lane_book_v = [(float(s["bid"]), float(s["ask"])) if (s.get("bid") is not None and s.get("ask") is not None
                                and s["why"] != "BOOK_UNUSABLE") else None for s in steps]
    F.Tape.crossing_print = (lambda *a, **k: False) if reject_model == "NEVER" else _orig_cp
    F.Lane_saved = F.Lane
    F.Lane = LaneTapeLane
    try:
        sched = [(s["t_in_window_s"], s["why"] != "BOOK_UNUSABLE", s.get("binding_exposure_usd"), s) for s in steps]
        im = {("LANE", "LANE"): "INPUT", ("LANE", "BRTI"): "BOOK_LANE", ("TAPE", "LANE"): "P_LANE", ("TAPE", "BRTI"): "TAPE"}[(book, p)]
        ln = F.run_window(m, tape, fv, sched, input_mode=im, lat=lat)
    finally:
        F.Lane = F.Lane_saved
        F.Tape.crossing_print = _orig_cp
    return ln


def live_orders(m):
    return sorted((r for r in live if r["market"] == m), key=lambda r: r["t_in_window_at_create_s"])


def live_pnl(m):
    return sum(r["filled_qty"] * r["value_at_settlement_per_share"] - (r.get("fee") or 0)
               for r in live if r["market"] == m and r["filled_qty"] > 0)


def evaluate(tag, **kw):
    res = []
    for m in wins:
        ln = run(m, **kw)
        lo = live_orders(m)[0]
        ro = ln.orders[0] if ln.orders else None
        r = {"w": m[-5:], "live": (lo["side"], lo["price"], round(lo["t_in_window_at_create_s"], 2), lo["state"][12:]),
             "rep": None if ro is None else (ro["side"], float(ro["price"]), round(ro["t_dec"] - ln.ws, 2), ro["state"]),
             "pnl_live": round(live_pnl(m), 4), "pnl_rep": round(ln.pnl(fv.up_won(m)), 4),
             "n_live": len(live_orders(m)), "n_rep": len(ln.orders)}
        r["open_ok"] = bool(ro) and r["rep"][0] == r["live"][0] and abs(r["rep"][1] - r["live"][1]) < 1e-9 \
            and abs(r["rep"][2] - r["live"][2]) <= 5.6
        r["open_outcome"] = (r["live"][3], r["rep"][3] if ro else None)
        res.append(r)
    d = sum(r["pnl_rep"] for r in res) - sum(r["pnl_live"] for r in res)
    s = {"tag": tag, "openings": sum(r["open_ok"] for r in res), "pnl_live": round(sum(r["pnl_live"] for r in res), 4),
         "pnl_rep": round(sum(r["pnl_rep"] for r in res), 4), "diff": round(d, 4),
         "win_within_0.002": sum(abs(r["pnl_rep"] - r["pnl_live"]) <= 0.002 + 1e-9 for r in res),
         "orders_live": sum(r["n_live"] for r in res), "orders_rep": sum(r["n_rep"] for r in res)}
    s["O"] = s["openings"] >= 30
    s["P"] = abs(d) <= 0.010 + 1e-9 and s["win_within_0.002"] >= 32
    s["PASS"] = s["O"] and s["P"]
    from collections import Counter
    s["opening_outcome_live_to_rep"] = {"%s->%s" % k: v for k, v in Counter(r["open_outcome"] for r in res if r["open_ok"]).items()}
    return s, res


if __name__ == "__main__":
    out = {}
    for tag, kw in [("PRIMARY LANE-tape, LANE reject, 0.45 s", {}),
                    ("LANE-tape, TAPE_LADDER reject", {"reject_model": "TAPE_LADDER"}),
                    ("LANE-tape, PRINT_ONLY reject", {"reject_model": "PRINT_ONLY"}),
                    ("LANE-tape, NEVER reject", {"reject_model": "NEVER"}),
                    ("LANE-tape, LANE reject, 0.38 s", {"lat": 0.38}),
                    ("LANE-tape, LANE reject, 0.57 s", {"lat": 0.57}),
                    ("BOOK_LANE (BRTI p_up), LANE reject", {"p": "BRTI"})]:
        s, res = evaluate(tag, **kw)
        print(json.dumps(s))
        out[tag] = {"summary": s, "windows": [{k: r[k] for k in ("w", "open_ok", "open_outcome", "pnl_live", "pnl_rep", "n_live", "n_rep")} for r in res]}
    json.dump(out, open(os.environ.get("OUT", "result.json"), "w"), indent=1, default=str)
