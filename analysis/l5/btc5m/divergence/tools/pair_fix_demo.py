"""Owner's scripted PAIR sequence through the REAL src/l5_btc5m_winwin_seed.propose() (phased=2, the live
campaign params), simulated FULL maker fills carried forward (an order
priced at the current maker bid fills fully; one priced below the bid rests unfilled on the static book), executor caps enforced in the demo:
  exposure (total all-in cost) <= 2.00 (also passed to propose as cap_usd, as the executor does),
  side cost <= 1.20 per side, unmatched $ (unmatched shares * heavy-side avg cost) <= 0.40 when the buy adds
  to it, window loss (worst-case settlement) >= -0.50. A buy that would breach a cap is REFUSED (as `_place`
  refuses) and the binding cap is printed; caps are never relaxed. Clip 0.05 is the controller's STRADDLE
  opening clip and does not apply to this mode's orders in this demo (executor-side; not modelled).
OFFLINE, SCRIPTED, SIMULATED fills; not a sim of market data and not venue-confirmed.
Usage (repo root): python analysis/l5/btc5m/divergence/tools/pair_fix_demo.py"""
import json, os, sys
from decimal import Decimal as D
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), *[".."] * 5)))
from src import l5_btc5m_winwin_seed as WW

UP, DN = WW.UP, WW.DOWN
CAP = {"exposure": D("2.00"), "side": D("1.20"), "unmatched": D("0.40"), "window_loss": D("0.50")}


def book_dn(dn_bid):
    a = D(1) - D(str(dn_bid)); return {"bid": str(a - D("0.02")), "ask": str(a)}


def book_up(up_bid):
    b = D(str(up_bid)); return {"bid": str(b), "ask": str(b + D("0.02"))}


def metrics(q, c):
    tot = c[UP] + c[DN]
    m = min(q[UP], q[DN])
    mc = sum(m * c[x] / q[x] for x in (UP, DN) if q[x] > 0)
    h = UP if q[UP] >= q[DN] else DN
    un = q[h] - m
    un_usd = un * c[h] / q[h] if q[h] > 0 else D(0)
    return dict(up=q[UP], dn=q[DN], cost=tot, matched=m, matched_profit=m - mc, unmatched=un,
                unmatched_usd=un_usd, pnl_up=q[UP] - tot, pnl_dn=q[DN] - tot, floor=min(q[UP], q[DN]) - tot)


def cap_breach(q, c, side, n, px):
    q2 = dict(q); c2 = dict(c); q2[side] += n; c2[side] += n * px
    a, b = metrics(q, c), metrics(q2, c2)
    if b["cost"] > CAP["exposure"]:
        return "EXPOSURE_2.00"
    if c2[side] > CAP["side"]:
        return "SIDE_1.20"
    if b["unmatched_usd"] > CAP["unmatched"] and b["unmatched_usd"] > a["unmatched_usd"]:
        return "UNMATCHED_0.40"
    if b["floor"] < -CAP["window_loss"]:
        return "WINDOW_LOSS_0.50"
    return None


class Demo:
    def __init__(self, cfg):
        self.cfg = cfg; self.q = {UP: D(0), DN: D(0)}; self.c = {UP: D(0), DN: D(0)}; self.fl = []; self.rows = []

    def fill(self, tag, side, n, px, kind):
        n, px = D(str(n)), D(str(px)); x = n * px + n * self.cfg["maker_fee_per_share"]
        self.q[side] += n; self.c[side] += x; self.fl.append((side, n, x))
        r = dict(tag=tag, kind=kind, side=side, qty=n, px=px, **metrics(self.q, self.c)); self.rows.append(r)
        print("  %-10s BUY %5s %-4s @%s | inv UP %5s DN %5s | cost %.4f | matched %5s profit %+.4f | unmatched %5s "
              "$%.4f | UP-wins %+.4f DN-wins %+.4f | floor %+.4f"
              % (kind, n, side, px, r["up"], r["dn"], r["cost"], r["matched"], r["matched_profit"], r["unmatched"],
                 r["unmatched_usd"], r["pnl_up"], r["pnl_dn"], r["floor"]))
        return r

    def run(self, tag, book, t, maxsteps=20):
        print("\n== %s  t=%ss  UP bid %s  DOWN bid %s" % (tag, t, WW.bid_of(UP, book), WW.bid_of(DN, book)))
        out = []
        for _ in range(maxsteps):
            o, tr = WW.propose(qty=self.q, cost=self.c, pending=[], fills=self.fl, book=book,
                               t_in_window_s=D(t), cfg=self.cfg, cap_usd=CAP["exposure"])
            if o is None:
                print("  NO ACTION:", json.dumps({k: tr.get(k) for k in ("why", "refused", "phase")}, default=str))
                break
            assert o["post_only"] is True
            if o["price"] < WW.bid_of(o["side"], book):
                print("  RESTING (below the bid, not filled on this static book): %s BUY %s %s @%s"
                      % (o["kind"], o["qty"], o["side"], o["price"]))
                out.append(("REST", None, o)); break
            cb = cap_breach(self.q, self.c, o["side"], o["qty"], o["price"])
            if cb:
                print("  REFUSED by executor cap %s: %s BUY %s %s @%s" % (cb, o["kind"], o["qty"], o["side"],
                                                                         o["price"]))
                out.append(("CAP", cb, o)); break
            out.append(("FILL", self.fill(tag, o["side"], o["qty"], o["price"], o["kind"]), o))
        return out


def sequence(cfg=None):
    cfg = cfg or WW.config({WW.PARAMS_ENV: json.dumps({"phased": 2})})
    d = Demo(cfg)
    print("cfg:", {k: str(cfg[k]) for k in ("phased", "pair_q", "pair_margin_early", "add_qty",
                                            "max_imbalance_shares", "seed_downside_usd", "mode", "retain_frac")})
    print("\n== 1-2 scripted fills")
    d.fill("1", UP, "1.20", "0.60", "SCRIPTED")
    d.fill("2", DN, "1.00", "0.40", "SCRIPTED")
    steps = {"3": d.run("3. DOWN falls to 0.20", book_dn("0.20"), 60),
             "4": d.run("4. UP falls to 0.45", book_up("0.45"), 120),
             "5": d.run("5. DOWN falls to 0.10", book_dn("0.10"), 180)}
    return d, steps


if __name__ == "__main__":
    sequence()


def owner_cycle(cfg=None):
    """owner's illustrative cycle (#251), scaled 1:100 like the sequence above: early 1 UP @0.50 + 1 DOWN @0.40
    (scripted), then the book offers DOWN @0.25, DOWN @0.15, later UP @0.65, UP @0.75; the REAL controller decides.
    Target (unscaled): 300 each, cost $270, settles $300, +$30 either way -> scaled 3/3, $2.70, +$0.30. The
    scaled target itself exceeds exposure 2.00 (2.70) and side 1.20 (UP cost 1.90): caps bind by construction."""
    cfg = cfg or WW.config({WW.PARAMS_ENV: json.dumps({"phased": 2})})
    d = Demo(cfg)
    print("\n######## owner cycle (scaled 1:100)")
    d.fill("e1", UP, "1", "0.50", "SCRIPTED")
    d.fill("e2", DN, "1", "0.40", "SCRIPTED")
    steps = {"DOWN 0.25": d.run("book DOWN 0.25", book_dn("0.25"), 40),
             "DOWN 0.15": d.run("book DOWN 0.15", book_dn("0.15"), 80),
             "UP 0.65": d.run("book UP 0.65", book_up("0.65"), 150),
             "UP 0.75": d.run("book UP 0.75", book_up("0.75"), 200),
             "late UP 0.75": d.run("late, book UP 0.75", book_up("0.75"), 240)}
    r = metrics(d.q, d.c)
    print("\n  RESULT  UP %s DOWN %s cost %.4f | UP-wins %+.4f DOWN-wins %+.4f | target 3/3 cost 2.70 +0.30 each"
          % (r["up"], r["dn"], r["cost"], r["pnl_up"], r["pnl_dn"]))
    return d, steps


def no_reversal(cfg=None):
    """early lot 1 UP @0.50, then UP only falls (DOWN only rises) and never comes back: the controller must never
    buy a loss-making pair; the residual settlement loss is in the net."""
    cfg = cfg or WW.config({WW.PARAMS_ENV: json.dumps({"phased": 2})})
    d = Demo(cfg)
    print("\n######## no-reversal losing case")
    d.fill("e1", UP, "1", "0.50", "SCRIPTED")
    steps = {}
    for t, upb in ((30, "0.40"), (90, "0.30"), (150, "0.20"), (230, "0.10"), (290, "0.05")):
        steps[upb] = d.run("UP bid falls to %s" % upb, book_up(upb), t)
    r = metrics(d.q, d.c)
    print("\n  RESULT  UP %s DOWN %s cost %.4f | UP-wins %+.4f DOWN-wins %+.4f (residual loss in net)"
          % (r["up"], r["dn"], r["cost"], r["pnl_up"], r["pnl_dn"]))
    return d, steps


if __name__ == "__main__" and "--all" in sys.argv:
    owner_cycle()
    no_reversal()
