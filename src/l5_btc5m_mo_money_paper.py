"""BTC5m MO MONEY PAPER ADAPTER: offline replay of the pure proposer on recorded quote tapes.

Issue #260, section 3. PAPER ONLY. Nothing here touches a venue, a ledger, a
credential or the executor. Every "fill" below is a MODELLED fill under a
stated rule, and every dollar figure is settlement arithmetic on modelled
fills: no number this module prints is a trading result, realized or
expected. Reports from it are development evidence for comparing variants
on identical starts, never proof of profitability.

THE CLOCK. Decisions are taken every `decide_every_s` (1 s) from the first
recorded row; the book a decision sees is the latest recorded row at or
before its time, and the causal history it is handed stops there too. An
order sent at t is at the venue from t + `arrival_s` (250 ms); a cancel
requested at t is confirmed at t + `cancel_s`, and the order can still fill
in between (the cancel race). Nothing fills before arrival or after a
confirmed cancel.

FILL RULES (choose one, and say which in every report):
  print_through  a resting bid fills only against a RECORDED TRADE PRINT at
                 or under its price, after arrival, up to the print's
                 quantity. The rule of the frozen models. Needs tapes with
                 trades; a tape without prints can never fill under it.
  ask_through    the side's recorded ask stands at least one tick UNDER the
                 bid's price after arrival: someone sold through the price,
                 so a resting bid there would have printed. A proxy for
                 print-through on tapes that carry quotes only. Fills the
                 whole remainder (depth unknown): OPTIMISTIC on size.
  touch          the ask reaches the price. Optimistic on time and size;
                 kept only as an upper bound, never as evidence.

MODELLED FEES: `fee` per share on every modelled fill (the frozen models
used a zero maker commission; pass the real one to see the difference). No
rebate, no reward, no taker path.

THE AUDITOR (`audit`) re-derives every fill from the tape and the rule
independently of the run loop, checks arrival, cancel confirmation, price,
quantity, causality of every decision's book and history, and that cost
and quantity reconcile with the fills. A run with findings is not evidence
of anything.

CAMPAIGN FIGURES (`campaign`): per scheduled start, skips counted as zero;
per active start; matched-pair and open-lot settlement split on the lot
ledger convention of the proposer; loss tails; peak gross and peak
reserved worst case; drawdown of the cumulative net in start order.
"""
import json
import math
from decimal import Decimal as D

from src import l5_btc5m_mo_money as MM
from src import l5_btc5m_simple_rules as SR

UP, DOWN, SIDES = MM.UP, MM.DOWN, MM.SIDES
ZERO, ONE, TICK = MM.ZERO, MM.ONE, MM.TICK
FILL_RULES = ("print_through", "ask_through", "touch")
WINDOW_S = D("300")

#: REFERENCE CONFIGURATIONS for comparison on identical starts. They are this module's reading of the
#: frozen controls' COVER RULE only (the all-in pair ceiling); the frozen joint_71 / joint_73 / dynamic
#: models' entry and sizing logic is private and is NOT reproduced here. Do not call a result of these
#: "joint_71" or "joint_73".
PRESETS = {
    "cover_fixed_73": {"cover": "FIXED", "pair_ceiling": "0.73", "downside_usd": 175, "gross_usd": 200},
    "cover_fixed_71": {"cover": "FIXED", "pair_ceiling": "0.71", "downside_usd": 175, "gross_usd": 200},
    "cover_fixed_73_d150": {"cover": "FIXED", "pair_ceiling": "0.73", "downside_usd": 150, "gross_usd": 200},
    "cover_dynamic_d150": {"cover": "DYNAMIC", "pair_ceiling": "0.73", "dyn_time_relief": "0.10",
                           "dyn_inventory_relief": "0.10", "pair_ceiling_max": "0.95", "downside_usd": 150,
                           "gross_usd": 200},
}


def _d(x):
    return MM._d(x)


def _f(x):
    return None if x is None else float(x)


# ---------------------------------------------------------------------------------- tapes
def tape(market, rows, won=None):
    """rows: [(t, up_bid, up_ask[, bid_shares, ask_shares])] or dicts with those keys, optional
    "trades" [(up_price, qty)] since the previous row and "p_up"/"p_age_s". -> a tape dict, rows
    sorted by t, every number a Decimal."""
    out = []
    for r in rows:
        if isinstance(r, dict):
            row = dict(r)
        else:
            r = list(r)
            row = {"t": r[0], "bid": r[1], "ask": r[2]}
            if len(r) > 4:
                row.update(bid_shares=r[3], ask_shares=r[4])
        row["t"] = _d(row["t"])
        row["bid"], row["ask"] = _d(row.get("bid")), _d(row.get("ask"))
        for k in ("bid_shares", "ask_shares", "p_up", "p_age_s"):
            if row.get(k) is not None:
                row[k] = _d(row[k])
        row["trades"] = [(_d(p), _d(q)) for p, q in (row.get("trades") or ())]
        if row["t"] is None:
            raise ValueError("row without a time")
        out.append(row)
    out.sort(key=lambda r: r["t"])
    if won not in (None, UP, DOWN):
        raise ValueError("won must be UP, DOWN or None")
    return {"market": str(market), "won": won, "rows": out}


def load_quotes_jsonl(path, won=None):
    """pmus quote recorder rows {"slug","t","bid","ask",...} -> {slug: tape}. `won`: {slug: UP|DOWN}
    where the outcome is known (None: settlement unknown, net not computed)."""
    by = {}
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            if r.get("bid") is None or r.get("ask") is None:
                continue
            by.setdefault(r["slug"], []).append({"t": r["t"], "bid": r["bid"], "ask": r["ask"],
                                                 "bid_shares": r.get("bid_shares"), "ask_shares": r.get("ask_shares")})
    return {slug: tape(slug, rows, (won or {}).get(slug)) for slug, rows in sorted(by.items())}


def side_ask(side, row):
    """the ask a buyer of `side` meets, from a UP-terms row; None when the row is not two-sided."""
    b, a = row.get("bid"), row.get("ask")
    if b is None or a is None or not ZERO < b < a < ONE:
        return None
    return a if side == UP else ONE - b


def print_at_or_under(side, price, row):
    """total printed quantity at or under `price` for a buyer of `side` in this row's trades."""
    q = ZERO
    for p, n in row.get("trades") or ():
        if p is None or n is None or n <= ZERO:
            continue
        ps = p if side == UP else ONE - p
        if ps <= price:
            q += n
    return q


def fill_evidence(rule, side, price, row):
    """the quantity the rule says a resting bid of `side` at `price` fills from this row (None = all
    of its remainder)."""
    if rule == "print_through":
        q = print_at_or_under(side, price, row)
        return q if q > ZERO else ZERO
    ask = side_ask(side, row)
    if ask is None:
        return ZERO
    if rule == "ask_through":
        return None if ask <= price - TICK else ZERO
    if rule == "touch":
        return None if ask <= price else ZERO
    raise ValueError("unknown fill rule %r" % (rule,))


# ---------------------------------------------------------------------------------- the paper venue
class PaperVenue:
    """orders, modelled arrival, modelled cancel confirmation, modelled fills. Nothing else."""

    def __init__(self, rule, arrival_s, cancel_s, fee):
        if rule not in FILL_RULES:
            raise ValueError("unknown fill rule %r" % (rule,))
        self.rule, self.arrival_s, self.cancel_s, self.fee = rule, _d(arrival_s), _d(cancel_s), _d(fee)
        self.orders, self.fills, self.cancels = [], [], []

    def send(self, t, leg):
        o = {"id": len(self.orders) + 1, "side": leg["side"], "price": leg["price"], "qty": leg["qty"],
             "kind": leg["kind"], "sent_t": t, "live_t": t + self.arrival_s, "filled": ZERO, "cancel_t": None,
             "done_t": None, "fee_ps": self.fee}
        self.orders.append(o)
        return o

    def cancel(self, t, o):
        if o["cancel_t"] is None and o["done_t"] is None:
            o["cancel_t"] = t
            self.cancels.append({"id": o["id"], "t": t})

    def cancel_confirmed_t(self, o):
        return None if o["cancel_t"] is None else o["cancel_t"] + self.cancel_s

    def is_live(self, o, t):
        """at the venue at `t`: arrived, not filled in full, cancel not yet confirmed."""
        c = self.cancel_confirmed_t(o)
        return o["done_t"] is None and o["live_t"] <= t and (c is None or t < c)

    def remainder(self, o):
        return o["qty"] - o["filled"]

    def on_row(self, row):
        """model the fills this row evidences, in order-creation order."""
        t = row["t"]
        for o in self.orders:
            if not self.is_live(o, t):
                continue
            ev = fill_evidence(self.rule, o["side"], o["price"], row)
            if ev is None:
                q = self.remainder(o)
            else:
                q = min(ev, self.remainder(o))
            if q <= ZERO:
                continue
            o["filled"] += q
            self.fills.append({"id": o["id"], "t": t, "side": o["side"], "qty": q, "price": o["price"],
                               "fee": q * self.fee, "kind": o["kind"]})
            if o["filled"] >= o["qty"]:
                o["done_t"] = t

    def confirm_cancels(self, t):
        for o in self.orders:
            c = self.cancel_confirmed_t(o)
            if o["done_t"] is None and c is not None and c <= t:
                o["done_t"] = c

    def state(self, t):
        """(qty, cost, fills rows in order-row convention, own, rested, inflight, fill_t)"""
        qty, cost = {UP: ZERO, DOWN: ZERO}, {UP: ZERO, DOWN: ZERO}
        rows, own, rested, inflight, fill_t = [], [], [], [], {}
        for o in self.orders:
            if o["filled"] > ZERO:
                c = o["filled"] * o["price"] + o["filled"] * self.fee
                qty[o["side"]] += o["filled"]
                cost[o["side"]] += c
                rows.append((o["side"], o["filled"], c))
            if o["done_t"] is None and self.remainder(o) > ZERO:
                if o["cancel_t"] is None:
                    own.append((o["side"], self.remainder(o), o["price"]))
                    rested.append(None if t < o["live_t"] else t - o["live_t"])
                else:
                    inflight.append((o["side"], self.remainder(o), o["price"], self.remainder(o) * self.fee))
        for f in self.fills:
            fill_t[f["side"]] = max(fill_t.get(f["side"], f["t"]), f["t"])
        return qty, cost, rows, own, rested, inflight, fill_t


# ---------------------------------------------------------------------------------- one window
def run_window(tp, cfg, *, fee=ZERO, arrival_s="0.25", cancel_s="0.25", decide_every_s="1", fill_rule="ask_through",
               guard=None, cap_usd=None, limits=None):
    """one scheduled start on `tp` with `cfg` (MM.config result) -> the window report."""
    if not isinstance(cfg, dict):
        raise ValueError("cfg must be MM.config(...) result, got %r" % (cfg,))
    rows = tp["rows"]
    v = PaperVenue(fill_rule, arrival_s, cancel_s, fee)
    steps, reasons = [], {}
    peak_gross, peak_worst = ZERO, ZERO
    step_s = _d(decide_every_s)
    if not rows:
        t = WINDOW_S
    else:
        t = D(math.ceil(rows[0]["t"]))
    i = 0
    while t < WINDOW_S:
        #: the rows that have passed since the previous decision: fills, cancels, in order
        while i < len(rows) and rows[i]["t"] <= t:
            v.confirm_cancels(rows[i]["t"])
            v.on_row(rows[i])
            i += 1
        v.confirm_cancels(t)
        book_row = rows[i - 1] if i > 0 else None
        book = None
        if book_row is not None and book_row["bid"] is not None and book_row["ask"] is not None:
            book = {"bid": book_row["bid"], "ask": book_row["ask"], "age_s": t - book_row["t"]}
            for k in ("bid_shares", "ask_shares"):
                if book_row.get(k) is not None:
                    book[k] = book_row[k]
        hist = [(r["t"], r["bid"], r["ask"]) for r in rows[:i] if r["bid"] is not None and r["ask"] is not None]
        ref = None
        if book_row is not None and book_row.get("p_up") is not None:
            ref = {"p_up": book_row["p_up"], "age_s": (book_row.get("p_age_s") or ZERO) + (t - book_row["t"])}
        qty, cost, frows, own, rested, inflight, fill_t = v.state(t)
        want, ptr = MM.propose(qty=qty, cost=cost, fills=frows, pending=[], own=own, inflight=inflight, book=book,
                               t_in_window_s=t, cfg=cfg, fee=fee, cap_usd=cap_usd, limits=limits, guard=guard,
                               rested=rested, hist=hist, ref=ref, fill_t=fill_t)
        tr = ptr[MM.KEY]
        sent, cancelled = [], []
        live = [o for o in v.orders if o["done_t"] is None and o["cancel_t"] is None]
        #: a resting order is kept only when the wanted set repeats it at its price with a quantity not
        #: under its remainder (the executor's rule); otherwise it is cancelled by id
        for o in live:
            keep = any(w["side"] == o["side"] and w["price"] == o["price"] and w["qty"] >= v.remainder(o) for w in want)
            if not keep:
                v.cancel(t, o)
                cancelled.append(o["id"])
        for w in want:
            if any(o["side"] == w["side"] and o["price"] == w["price"] and o["cancel_t"] is None
                   and o["done_t"] is None for o in v.orders):
                continue
            #: nothing is placed on a side that still has an order of ours whose cancel is not confirmed
            #: (nor in the step that cancelled it), as the executor does
            if any(o["side"] == w["side"] and o["done_t"] is None for o in v.orders):
                reasons[(str(t), w["side"])] = "CANCEL_UNCONFIRMED_ON_SIDE"
                continue
            o = v.send(t, w)
            sent.append(o["id"])
        for s in SIDES:
            w = (tr.get("sides") or {}).get(s, {})
            if w.get("why"):
                reasons[(str(t), s)] = w["why"]
        gross_now = _d(tr.get("gross_after")) if tr.get("gross_after") is not None else _d(tr.get("gross_now"))
        worst_now = _d(tr.get("worst_reserved_after")) if tr.get("worst_reserved_after") is not None else _d(tr.get("worst_reserved_now"))
        if gross_now is not None:
            peak_gross = max(peak_gross, gross_now)
        if worst_now is not None:
            peak_worst = min(peak_worst, worst_now)
        steps.append({"t": t, "book_t": None if book_row is None else book_row["t"],
                      "book": None if book is None else (book["bid"], book["ask"]),
                      "hist_last_t": hist[-1][0] if hist else None,
                      "want": [(w["side"], w["price"], w["qty"], w["kind"]) for w in want],
                      "sent": sent, "cancelled": cancelled, "decisions": {s: (tr.get("sides") or {}).get(s, {}).get("decision") for s in SIDES},
                      "why": {s: (tr.get("sides") or {}).get(s, {}).get("why") for s in SIDES},
                      "all": (tr.get("why") or {}).get("ALL"), "stop": tr.get("stop"),
                      "gross": gross_now, "worst": worst_now})
        t += step_s
    #: the remaining rows (fills at the end of the tape), then everything still live is withdrawn
    while i < len(rows):
        v.confirm_cancels(rows[i]["t"])
        v.on_row(rows[i])
        i += 1
    for o in v.orders:
        if o["done_t"] is None:
            v.cancel(WINDOW_S, o)
            o["done_t"] = WINDOW_S + v.cancel_s
    return settle(tp, v, steps, reasons, peak_gross, peak_worst, fill_rule, arrival_s, cancel_s, fee, cfg)


def settle(tp, v, steps, reasons, peak_gross, peak_worst, fill_rule, arrival_s, cancel_s, fee, cfg):
    qty, cost, frows, _own, _r, _i, _ft = v.state(WINDOW_S)
    lg = SR.lots(frows)
    matched_pnl = sum((p["qty"] * (ONE - p["cost"]) for p in lg["pairs"]), ZERO)
    won = tp.get("won")
    pay = MM.payoffs(qty, cost)
    net = None if won is None else pay[won]
    open_pnl = None
    if won is not None:
        heavy = lg["side"]
        open_pnl = sum(((q * (ONE - u) if heavy == won else -q * u) for q, u in lg["open"]), ZERO)
        assert net == matched_pnl + open_pnl, (net, matched_pnl, open_pnl)
    return {
        "market": tp["market"], "won": won, "fill_rule": fill_rule, "arrival_s": str(_d(arrival_s)),
        "cancel_s": str(_d(cancel_s)), "fee_per_share": str(_d(fee)),
        "cfg": {k: str(v_) for k, v_ in cfg.items()},
        "active": bool(v.orders), "filled": bool(v.fills),
        "orders": [{k: (str(x) if isinstance(x, D) else x) for k, x in o.items()} for o in v.orders],
        "fills": [{k: (str(x) if isinstance(x, D) else x) for k, x in f.items()} for f in v.fills],
        "cancels": [{"id": c["id"], "t": str(c["t"])} for c in v.cancels],
        "n_orders": len(v.orders), "n_fills": len(v.fills), "n_cancels": len(v.cancels),
        "qty": {s: str(qty[s]) for s in SIDES}, "cost": {s: str(cost[s]) for s in SIDES},
        "matched_qty": str(lg["matched"]), "unmatched_qty": str(lg["unmatched"]), "heavy": lg["side"],
        "open_lots": [[str(q), str(u)] for q, u in lg["open"]],
        "payoff_if_up": str(pay[UP]), "payoff_if_down": str(pay[DOWN]),
        "matched_pnl": str(matched_pnl), "open_lot_pnl": None if open_pnl is None else str(open_pnl),
        "net": None if net is None else str(net),
        "peak_gross": str(peak_gross), "peak_reserved_worst": str(peak_worst),
        "steps": [{**st, "t": str(st["t"]), "book_t": None if st["book_t"] is None else str(st["book_t"]),
                   "book": None if st["book"] is None else [str(st["book"][0]), str(st["book"][1])],
                   "hist_last_t": None if st["hist_last_t"] is None else str(st["hist_last_t"]),
                   "want": [(s, str(p), str(q), k) for s, p, q, k in st["want"]],
                   "gross": None if st["gross"] is None else str(st["gross"]),
                   "worst": None if st["worst"] is None else str(st["worst"])} for st in steps],
        "skip_reasons": _count(reasons.values()),
        "label": "PAPER: modelled fills under the stated rule; not a trading result",
    }


def _count(items):
    out = {}
    for x in items:
        out[x] = out.get(x, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


# ---------------------------------------------------------------------------------- the auditor
def audit(report, tp):
    """independent re-derivation of every fill and every decision's causality from the tape and the
    report's stated rule -> list of findings (strings). Empty = clean."""
    found = []
    rule, arr, can, fee = report["fill_rule"], D(report["arrival_s"]), D(report["cancel_s"]), D(report["fee_per_share"])
    rows = tp["rows"]
    orders = {o["id"]: o for o in report["orders"]}
    by_order = {}
    for f in report["fills"]:
        by_order.setdefault(f["id"], []).append(f)
    for oid, o in orders.items():
        sent, live = D(o["sent_t"]), D(o["live_t"])
        if live != sent + arr:
            found.append("order %s: arrival %s is not sent %s + %s" % (oid, live, sent, arr))
        cum = ZERO
        ct = None if o["cancel_t"] is None else D(o["cancel_t"]) + can
        for f in by_order.get(oid, ()):
            t, q, px = D(f["t"]), D(f["qty"]), D(f["price"])
            if px != D(o["price"]):
                found.append("fill of %s at %s: price %s is not the order's %s" % (oid, t, px, o["price"]))
            if t < live:
                found.append("fill of %s at %s before arrival %s" % (oid, t, live))
            if ct is not None and t >= ct:
                found.append("fill of %s at %s after cancel confirmed %s" % (oid, t, ct))
            cum += q
            if cum > D(o["qty"]):
                found.append("order %s over-filled: %s of %s" % (oid, cum, o["qty"]))
            if D(f["fee"]) != q * fee:
                found.append("fill of %s: fee %s is not %s" % (oid, f["fee"], q * fee))
            row = next((r for r in rows if r["t"] == t), None)
            if row is None:
                found.append("fill of %s at %s: no tape row at that time" % (oid, t))
                continue
            ev = fill_evidence(rule, o["side"], D(o["price"]), row)
            if ev is not None and (ev <= ZERO or q > ev):
                found.append("fill of %s at %s: the tape evidences %s under %s, %s was filled" % (oid, t, ev, rule, q))
            if ev is None and fill_evidence(rule, o["side"], D(o["price"]), row) is None and q != D(o["qty"]) - (cum - q):
                found.append("fill of %s at %s: a whole-remainder rule filled %s, remainder was %s" % (
                    oid, t, q, D(o["qty"]) - (cum - q)))
        if cum != D(o["filled"]):
            found.append("order %s: filled %s but fills sum to %s" % (oid, o["filled"], cum))
    #: inventory reconciles with the fills
    qty, cost = {UP: ZERO, DOWN: ZERO}, {UP: ZERO, DOWN: ZERO}
    for f in report["fills"]:
        qty[f["side"]] += D(f["qty"])
        cost[f["side"]] += D(f["qty"]) * (D(f["price"]) + fee)
    for s in SIDES:
        if qty[s] != D(report["qty"][s]) or cost[s] != D(report["cost"][s]):
            found.append("side %s: reported %s/%s, fills give %s/%s" % (s, report["qty"][s], report["cost"][s], qty[s], cost[s]))
    pay = {o: qty[o] - cost[UP] - cost[DOWN] for o in SIDES}
    if str(pay[UP]) != report["payoff_if_up"] and pay[UP] != D(report["payoff_if_up"]):
        found.append("payoff if UP: reported %s, fills give %s" % (report["payoff_if_up"], pay[UP]))
    if pay[DOWN] != D(report["payoff_if_down"]):
        found.append("payoff if DOWN: reported %s, fills give %s" % (report["payoff_if_down"], pay[DOWN]))
    if report["net"] is not None and D(report["net"]) != pay[report["won"]]:
        found.append("net: reported %s, fills give %s" % (report["net"], pay[report["won"]]))
    #: causality: a decision's book and history are at or before its time; orders are sent at decision times
    sent_at = {D(o["sent_t"]) for o in report["orders"]}
    times = set()
    for st in report["steps"]:
        t = D(st["t"])
        times.add(t)
        if st["book_t"] is not None and D(st["book_t"]) > t:
            found.append("step %s decided on a book from %s" % (t, st["book_t"]))
        if st["hist_last_t"] is not None and D(st["hist_last_t"]) > t:
            found.append("step %s saw history from %s" % (t, st["hist_last_t"]))
        if st["book_t"] is not None:
            latest = max((r["t"] for r in rows if r["t"] <= t), default=None)
            if latest != D(st["book_t"]):
                found.append("step %s used book row %s, latest at or before it is %s" % (t, st["book_t"], latest))
    for t in sent_at:
        if t not in times:
            found.append("an order was sent at %s, not a decision time" % t)
    #: at most one order of ours live per side at any decision time (the executor's shape)
    for st in report["steps"]:
        t = D(st["t"])
        for s in SIDES:
            live = [o for o in report["orders"] if o["side"] == s and D(o["sent_t"]) <= t and o["cancel_t"] is None
                    and (o["done_t"] is None or D(o["done_t"]) > t)]
            if len(live) > 1:
                found.append("step %s: %d live orders on %s" % (t, len(live), s))
    return found


# ---------------------------------------------------------------------------------- many starts
def campaign(tapes, cfg, *, audit_each=True, **kw):
    """every tape in order -> per-window reports and the aggregate. Skips (no order sent) count as
    zero. Tapes without a known outcome contribute to activity and payoff figures but not to net."""
    reports, findings = [], {}
    for tp in tapes:
        rep = run_window(tp, cfg, **kw)
        if audit_each:
            f = audit(rep, tp)
            if f:
                findings[tp["market"]] = f
        reports.append(rep)
    nets = [D(r["net"]) for r in reports if r["net"] is not None]
    scheduled = len(reports)
    active = sum(1 for r in reports if r["active"])
    filled = sum(1 for r in reports if r["filled"])
    known = sum(1 for r in reports if r["net"] is not None)
    cum, peak, dd = ZERO, ZERO, ZERO
    for n in nets:
        cum += n
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
    total = sum(nets, ZERO)
    matched = sum((D(r["matched_pnl"]) for r in reports if r["net"] is not None), ZERO)
    open_ = sum((D(r["open_lot_pnl"]) for r in reports if r["open_lot_pnl"] is not None), ZERO)
    return {
        "label": "PAPER: modelled fills; skips count as zero; not a trading result",
        "fill_rule": kw.get("fill_rule", "ask_through"), "arrival_s": str(_d(kw.get("arrival_s", "0.25"))),
        "fee_per_share": str(_d(kw.get("fee", ZERO))),
        "scheduled": scheduled, "active": active, "filled": filled, "settled_known": known,
        "skips": scheduled - active,
        "net_total": str(total), "matched_pnl": str(matched), "open_lot_pnl": str(open_),
        "net_per_scheduled": None if not known else str((total / known).quantize(D("0.0001"))),
        "net_per_active": None if not [r for r in reports if r["active"] and r["net"] is not None] else str(
            (total / sum(1 for r in reports if r["active"] and r["net"] is not None)).quantize(D("0.0001"))),
        "losses_le_100": sum(1 for n in nets if n <= -100), "losses_le_150": sum(1 for n in nets if n <= -150),
        "worst_window": None if not nets else str(min(nets)), "best_window": None if not nets else str(max(nets)),
        "max_drawdown": str(dd),
        "peak_gross": str(max((D(r["peak_gross"]) for r in reports), default=ZERO)),
        "peak_reserved_worst": str(min((D(r["peak_reserved_worst"]) for r in reports), default=ZERO)),
        "orders": sum(r["n_orders"] for r in reports), "fills": sum(r["n_fills"] for r in reports),
        "cancels": sum(r["n_cancels"] for r in reports),
        "skip_reasons": _count(k for r in reports for k, n in r["skip_reasons"].items() for _ in range(n)),
        "audit_findings": findings,
        "windows": [{k: r[k] for k in ("market", "won", "active", "filled", "n_orders", "n_fills", "n_cancels",
                                       "matched_pnl", "open_lot_pnl", "net", "payoff_if_up", "payoff_if_down",
                                       "peak_gross", "peak_reserved_worst")} for r in reports],
    }


def compare(tapes, variants, **kw):
    """{name: config JSON or dict} -> {name: campaign summary} on the identical tapes."""
    out = {}
    for name, raw in variants.items():
        cfg = MM.config(json.dumps(raw) if isinstance(raw, dict) else raw)
        if cfg == MM.INVALID:
            out[name] = {"error": "CONFIG_INVALID"}
            continue
        out[name] = campaign(tapes, cfg, **kw)
    return out


def table(summaries):
    """a plain-text comparison table of `compare` output."""
    cols = ("scheduled", "active", "filled", "net_total", "net_per_scheduled", "matched_pnl", "open_lot_pnl",
            "losses_le_100", "losses_le_150", "max_drawdown", "peak_gross", "orders", "fills", "cancels")
    lines = ["%-24s" % "variant" + "".join("%18s" % c for c in cols)]
    for name, s in summaries.items():
        if "error" in s:
            lines.append("%-24s %s" % (name, s["error"]))
            continue
        lines.append("%-24s" % name + "".join("%18s" % (s.get(c) if s.get(c) is not None else "-") for c in cols))
    lines.append("PAPER figures under fill rule %r, arrival %s s, fee %s/share: modelled fills, not results."
                 % (next(iter(summaries.values())).get("fill_rule"), next(iter(summaries.values())).get("arrival_s"),
                    next(iter(summaries.values())).get("fee_per_share")) if summaries else "")
    return "\n".join(lines)
