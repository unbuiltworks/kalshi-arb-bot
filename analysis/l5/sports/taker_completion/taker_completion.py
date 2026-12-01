"""Maker entry + taker completion vs maker-only, on OUR real fills (1 Dec 2026).

Research only. Nothing here places, changes or cancels an order.

Question: after one of our maker bids fills, would immediately BUYING the
opposite side at its executable ask (pair lock) have beaten what the
maker-only path actually realized for that fill at settlement, after the
PMUS API taker fee, with and without the 70% API taker rebate?

Labels (never mixed):
  SETTLED / REALIZED  maker-only result of the real fills, valued at the
                      venue's public settlement price.
  SIMULATED           the taker-completion leg: price taken from a recorded
                      public tape (T1) or from the bot's own logged book
                      (T2); fee from the published formula; NOT a fill.

Inputs (read in place; nothing copied):
  fills   analysis/l5/sports/reward_economics_20261127/orders_fills_22_27nov.json
          scratchpad raw3/events.jsonl (27-28 Nov production export, FILL lines)
          railway_extract_20261201.json (this dir; Railway FILL lines 28-30 Nov)
          analysis/l5/sports/throughput/brain_counterfactual_20261130_tape.jsonl.gz
  books   T1 public tapes, 3 s frames: scratchpad tonight/quotes_[ab].jsonl
          (22 Nov, touch size + 3-level size sum), scratchpad
          rec/cross_venue_20261128_*.jsonl (28 Nov, 3 displayed levels/side)
          T2 bot logs (YES bid/ask, no size): RN1_QUOTE / BEST_BID_QUOTE /
          SELECTED / jump_pause lines and FILL_MARKOUT horizons from scratchpad
          logs/*.json, raw*/events.jsonl, acq/ev.jsonl.gz, the 30 Nov brain
          tape and railway_extract_20261201.json
  settle  settle_cache.json (this dir), built from the repo's caches and
          the public gateway /v1/markets/{slug}/bbo (settlementPx)

Run:  python3 analysis/l5/sports/taker_completion/taker_completion.py
      TC_FETCH=1 refreshes missing settlements with public GETs.
"""
import bisect
import collections
import datetime as dt
import glob
import gzip
import json
import os
import random
import sys
from decimal import Decimal as D, ROUND_HALF_EVEN, ROUND_CEILING

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
SCR = os.environ.get(
    "TC_SCRATCH",
    "/tmp/claude-0/-home-user-kalshi-arb-bot/"
    "dfd6c478-98b1-5b09-ba6a-de4e42bef2ef/scratchpad")
OUT = os.path.join(HERE, "taker_completion_result.json")
SETTLE = os.path.join(HERE, "settle_cache.json")

FOUR = {"nba", "nhl", "cfb", "cbb"}
LAT = (0.5, 2.0, 5.0)
THETA = D("0.0695")           # PMUS API taker coefficient (docs + owner)
THETA_TIER1 = D("0.095")      # engine default (production boot) - sensitivity
REBATE = D("0.70")            # API taker rebate programme, 21 Nov - 31 Dec
ACK_S = 1.12                  # median decision -> order ack, LATENCY_20261201
T1_MAX_WAIT = 10.0            # fresh tape snapshot within this after t+L
T2_MAX_WAIT = 10.0            # bot-log observation within this after t+L
CENT = D("0.01")


def ts(s):
    s = str(s).replace("Z", "+00:00")
    if "+" not in s[10:]:
        s += "+00:00"
    return dt.datetime.fromisoformat(s).timestamp()


def sport(slug):
    p = slug.split("-")
    return p[1] if len(p) > 1 else "?"


def key(slug):
    """Common market key: drop the venue prefix (aec-, atc-, ...)."""
    for pre in ("aec-", "atc-", "asc-", "tsc-"):
        if slug.startswith(pre):
            return slug[len(pre):]
    return slug


# ------------------------------------------------------------------ fees
def fee(px, qty, theta=THETA, rounding="half_even"):
    """theta * C * p * (1 - p) for one taker order, rounded to the cent:
    banker's rounding (docs.polymarket.us/fees) or ceiling (engine)."""
    raw = theta * D(str(qty)) * D(str(px)) * (1 - D(str(px)))
    mode = ROUND_HALF_EVEN if rounding == "half_even" else ROUND_CEILING
    return float(raw.quantize(CENT, rounding=mode))


def walk_fee(levels, theta=THETA, rounding="half_even"):
    """One aggressive order that sweeps several levels: the venue caps the
    order's total at the rounding of the cumulative exact fee (docs); we
    charge that cap (an upper bound on what is collected)."""
    raw = sum(theta * D(str(q)) * D(str(p)) * (1 - D(str(p)))
              for p, q in levels)
    mode = ROUND_HALF_EVEN if rounding == "half_even" else ROUND_CEILING
    return float(D(raw).quantize(CENT, rounding=mode))


# ----------------------------------------------------------------- fills
def load_fills():
    fills, seen = [], set()

    def add(t, slug, side, px, qty, oid, phase, late, src):
        k = (oid, round(t, 1), float(qty))
        if k in seen:
            if late is not None:
                for r in fills:
                    if (r["order_id"], round(r["t"], 1), r["qty"]) == k and \
                            r["seen_late_s"] is None:
                        r["seen_late_s"] = late
            return
        seen.add(k)
        fills.append({"t": t, "slug": slug, "side": side, "px": float(px),
                      "qty": float(qty), "order_id": oid, "phase": phase,
                      "seen_late_s": late, "src": src})

    f = json.load(open(os.path.join(
        REPO, "analysis/l5/sports/reward_economics_20261127/"
        "orders_fills_22_27nov.json")))
    for x in f["fills"]:
        add(ts(x["t"]), x["slug"], x["side"], x["px"], x["qty"],
            x["order_id"], x.get("phase"), None, "orders_fills_22_27nov")
    msgs = []
    for p in glob.glob(os.path.join(SCR, "raw*/events.jsonl")):
        msgs += [json.loads(ln)["m"] for ln in open(p)]
    for p in glob.glob(os.path.join(SCR, "logs/*.json")):
        try:
            d = json.load(open(p))
        except Exception:                                  # noqa: BLE001
            continue
        if isinstance(d, dict):
            msgs += [r["message"] for r in d.get("deploy") or []]
    if msgs:
        for m in msgs:
            if "L5_LIVE_HB" in m or not m.startswith("PMUS_TWO_SIDED "):
                continue
            try:
                j = json.loads(m[15:])
            except Exception:                              # noqa: BLE001
                continue
            if j.get("kind") == "FILL":
                add(ts(j["t"]), j["slug"], j["side"], j["px"], j["qty"],
                    j["order_id"], j.get("phase"), j.get("seen_late_s"),
                    "prod_log_export")
    rx = json.load(open(os.path.join(HERE, "railway_extract_20261201.json")))
    for t, slug, side, px, qty, oid, phase, late in rx["fills"]:
        add(ts(t), slug, side, px, qty, oid, phase, late, "railway_extract")
    for j in brain_tape():
        if j["kind"] == "FILL":
            add(ts(j["t"]), j["slug"], j["side"], j["px"], j["qty"],
                j["order_id"], j.get("phase"), j.get("seen_late_s"),
                "brain_tape_30nov")
    fills.sort(key=lambda r: (r["slug"], r["t"]))
    return fills


_BT = None


def brain_tape():
    global _BT
    if _BT is None:
        _BT = [json.loads(ln) for ln in gzip.open(os.path.join(
            REPO, "analysis/l5/sports/throughput/"
            "brain_counterfactual_20261130_tape.jsonl.gz"), "rt")]
    return _BT


# ------------------------------------------------------------ settlement
def load_settle(slugs):
    c = {}
    for p in (os.path.join(SCR, "profcamp/settle.json"),
              os.path.join(REPO, "analysis/l5/sports/throughput/"
                           "inventory_selection_settle.json"), SETTLE):
        if os.path.exists(p):
            for k, v in json.load(open(p)).items():
                if v is not None:
                    c[k] = v
    for j in brain_tape():
        if j["kind"] == "SETTLEMENT_RECORDED":
            c.setdefault(j["slug"], str(j["px"]))
    if os.environ.get("TC_FETCH") == "1":
        import urllib.request
        for s in sorted(set(slugs)):
            if c.get(s) is not None:
                continue
            try:
                req = urllib.request.Request(
                    "https://gateway.polymarket.us/v1/markets/%s/bbo" % s,
                    headers={"User-Agent": "research-client"})
                d = json.load(urllib.request.urlopen(req, timeout=15))
                md = d.get("marketData") or {}
                px = (md.get("settlementPx") or {}).get("value")
                st = str(md.get("state"))
                if px is not None and ("EXPIRED" in st or "SETTLED" in st):
                    c[s] = px
            except Exception:                              # noqa: BLE001
                pass
    keep = {s: c.get(s) for s in sorted(set(slugs))}
    json.dump(keep, open(SETTLE, "w"), indent=0, sort_keys=True)
    return {k: (None if v is None else float(v)) for k, v in keep.items()}


# ------------------------------------------------------------- books: T1
def load_t1(keys_needed):
    """{market key: sorted [(t, yes_bid, [(px, qty)...] bid levels,
    yes_ask, ask levels, depth_kind)]}.  Public recorded tapes only."""
    out = collections.defaultdict(list)
    for p in sorted(glob.glob(os.path.join(SCR, "tonight/quotes_*.jsonl"))):
        for ln in open(p):
            r = json.loads(ln)
            k = key(r.get("slug", ""))
            if k not in keys_needed or r.get("ub") is None or \
                    r.get("ua") is None:
                continue
            # touch size known; ub3/ua3 here is the SUM of 3 levels, prices
            # of levels 2-3 not recorded
            out[k].append((r["t"], r["ub"], [(r["ub"], r.get("ubq") or 0)],
                           r["ua"], [(r["ua"], r.get("uaq") or 0)],
                           "touch_only"))
    for p in sorted(glob.glob(os.path.join(SCR, "rec/cross_venue_*.jsonl"))):
        with open(p) as fh:
            for ln in fh:
                if '"slug"' not in ln[:12]:
                    continue
                r = json.loads(ln)
                k = key(r["slug"])
                if k not in keys_needed or r.get("ub") is None or \
                        r.get("ua") is None:
                    continue
                bl = [tuple(x) for x in (r.get("ub3") or [])] or \
                    [(r["ub"], r.get("ubq") or 0)]
                al = [tuple(x) for x in (r.get("ua3") or [])] or \
                    [(r["ua"], r.get("uaq") or 0)]
                out[k].append((r.get("tu") or r.get("ti"), r["ub"], bl,
                               r["ua"], al, "3_levels"))
    fresh = {}
    for k in out:
        rows = sorted(out[k], key=lambda x: x[0])
        keep, prev = [], None
        for r in rows:
            sig = (r[1], r[3], str(r[2]), str(r[4]))
            if sig != prev:
                keep.append(r)
            prev = sig
        fresh[k] = keep
    return fresh


# ------------------------------------------------------------- books: T2
def load_t2():
    """{slug: sorted [(t, yes_bid, yes_ask, kind)]} from the bot's own logs."""
    obs = collections.defaultdict(list)

    def take(j, t=None):
        k, s = j.get("kind"), j.get("slug")
        try:
            if k in ("RN1_QUOTE", "BEST_BID_QUOTE", "SELECTED") and \
                    j.get("bid") and j.get("ask"):
                obs[s].append((t or ts(j["t"]), float(j["bid"]),
                               float(j["ask"]), k))
            elif k == "jump_pause" and isinstance(j.get("new"), dict):
                obs[s].append((t or ts(j["t"]), float(j["new"]["bid"]),
                               float(j["new"]["ask"]), k))
        except Exception:                                  # noqa: BLE001
            return

    def from_msg(m):
        if "L5_LIVE_HB" in m or not m.startswith("PMUS_TWO_SIDED "):
            return None
        try:
            return json.loads(m[15:])
        except Exception:                                  # noqa: BLE001
            return None

    for p in glob.glob(os.path.join(SCR, "logs/*.json")):
        try:
            d = json.load(open(p))
        except Exception:                                  # noqa: BLE001
            continue
        for r in (d.get("deploy") or []) if isinstance(d, dict) else []:
            j = from_msg(r["message"])
            if j:
                take(j)
    for p in glob.glob(os.path.join(SCR, "raw*/events.jsonl")):
        for ln in open(p):
            j = from_msg(json.loads(ln)["m"])
            if j:
                take(j)
    p = os.path.join(SCR, "acq/ev.jsonl.gz")
    if os.path.exists(p):
        for ln in gzip.open(p, "rt"):
            take(json.loads(ln))
    for j in brain_tape():
        take(j)
    rx = json.load(open(os.path.join(HERE, "railway_extract_20261201.json")))
    for t, slug, b, a, k in rx["book_obs"]:
        obs[slug].append((ts(t), float(b), float(a), k + "(railway)"))
    for s in obs:
        obs[s] = sorted(set(obs[s]))
    return obs


BEFORE = {}


def load_markouts():
    """{order_id: [(seconds after fill, yes_bid, yes_ask)]} - the bot's
    FILL_MARKOUT horizons (observed at horizon + late_s)."""
    mo = {}

    def take(j):
        if j.get("kind") != "FILL_MARKOUT":
            return
        pts = []
        for h, v in (j.get("h") or {}).items():
            if isinstance(v, dict) and v.get("bid") is not None:
                pts.append((float(h) + float(v.get("late_s") or 0),
                            float(v["bid"]), float(v["ask"])))
        mo[j["order_id"]] = sorted(pts)
        bb = j.get("book_before") or {}
        if bb.get("bid") is not None and bb.get("ask") is not None:
            BEFORE[j["order_id"]] = (float(bb["bid"]), float(bb["ask"]),
                                     bb.get("age_s"))

    for p in glob.glob(os.path.join(SCR, "logs/*.json")):
        try:
            d = json.load(open(p))
        except Exception:                                  # noqa: BLE001
            continue
        for r in (d.get("deploy") or []) if isinstance(d, dict) else []:
            m = r["message"]
            if "L5_LIVE_HB" in m or "FILL_MARKOUT" not in m:
                continue
            try:
                take(json.loads(m[15:]))
            except Exception:                              # noqa: BLE001
                pass
    for p in glob.glob(os.path.join(SCR, "raw*/events.jsonl")):
        for ln in open(p):
            m = json.loads(ln)["m"]
            if "L5_LIVE_HB" in m or "FILL_MARKOUT" not in m:
                continue
            try:
                take(json.loads(m[15:]))
            except Exception:                              # noqa: BLE001
                pass
    for j in brain_tape():
        take(j)
    rx = json.load(open(os.path.join(HERE, "railway_extract_20261201.json")))
    for oid, hs in rx["markouts"].items():
        mo[oid] = sorted((float(h) + v[0], v[1], v[2])
                         for h, v in hs.items())
    for oid, (b, a, age) in rx.get("markout_book_before", {}).items():
        BEFORE[oid] = (b, a, age)
    return mo


# ------------------------------------------------------------ orientation
def tape_orientation(t1, t2, fills):
    """Check each tape market's YES against the bot's logged YES (and the
    YES-equivalent price of our own fills): if the tape mid tracks
    1 - bot mid better, the tape is flipped for that key."""
    flip = {}
    for k, rows in t1.items():
        bot = []
        for s, v in t2.items():
            if key(s) == k:
                bot += v
        for f in fills:
            if key(f["slug"]) == k:
                y = f["px"] if f["side"] == "YES" else 1 - f["px"]
                bot.append((f["t"], y - 0.005, y + 0.005, "own_fill"))
        if not bot:
            flip[k] = None
            continue
        tt = [r[0] for r in rows]
        d_same = d_flip = n = 0
        for t, b, a, _ in bot:
            i = bisect.bisect_right(tt, t) - 1
            if i < 0 or t - tt[i] > 5:
                continue
            m_t = (rows[i][1] + rows[i][3]) / 2
            m_b = (b + a) / 2
            d_same += abs(m_t - m_b)
            d_flip += abs(m_t - (1 - m_b))
            n += 1
        flip[k] = None if n < 3 else (d_flip < d_same)
    return flip


# ------------------------------------------------------- maker-only units
def units_from_fills(fills, settle):
    """FIFO pairing per market. Each fill quantity that INCREASES the
    market's unpaired inventory is an opportunity unit; a later opposite
    fill that pairs it is consumed into that unit (pair P&L), the rest
    settles unpaired.  Sum of unit values == settled P&L of the fills."""
    by = collections.defaultdict(list)
    for f in fills:
        by[f["slug"]].append(f)
    units = []
    for slug, fs in by.items():
        fs.sort(key=lambda r: r["t"])
        spx = settle.get(slug)
        open_q = {"YES": [], "NO": []}  # FIFO of [unit, remaining qty]
        for f in fs:
            q, side = f["qty"], f["side"]
            opp = "NO" if side == "YES" else "YES"
            # pair against opposite open inventory first
            while q > 1e-9 and open_q[opp]:
                u, rem = open_q[opp][0]
                m = min(q, rem)
                u["paired_q"] += m
                u["pair_cost_sum"] += m * f["px"]
                u["completers"].append({"t": f["t"], "px": f["px"], "q": m,
                                        "dt_s": round(f["t"] - u["t"], 1)})
                rem -= m
                q -= m
                if rem <= 1e-9:
                    open_q[opp].pop(0)
                else:
                    open_q[opp][0][1] = rem
            if q > 1e-9:
                u = dict(f, qty=q, unit_qty=q, paired_q=0.0,
                         pair_cost_sum=0.0, completers=[],
                         settle_yes=spx, sport=sport(slug))
                units.append(u)
                open_q[side].append([u, q])
    for u in units:
        u["unpaired_q"] = round(u["unit_qty"] - u["paired_q"], 6)
        pay = None if u["settle_yes"] is None else (
            u["settle_yes"] if u["side"] == "YES" else 1 - u["settle_yes"])
        u["side_payout"] = pay
        pair_pnl = u["paired_q"] * (1 - u["px"]) - u["pair_cost_sum"]
        u["maker_pair_pnl"] = pair_pnl
        u["maker_resid_pnl"] = None if pay is None else \
            u["unpaired_q"] * (pay - u["px"])
        u["maker_pnl"] = None if pay is None else \
            pair_pnl + u["maker_resid_pnl"]
    return units


# ----------------------------------------------------- opposite-side quote
def opposite_quote(u, lat, t1, flip, t2, mo):
    """Executable price to BUY the opposite side at fill time + lat.
    YES fill -> buy NO at 1 - YES bid (depth = YES bid size).
    NO fill  -> buy YES at the YES ask (depth = YES ask size).
    Returns dict or None."""
    t_need = u["t"] + lat
    k = key(u["slug"])
    cands = []
    rows = t1.get(k)
    if rows and flip.get(k) is not None:
        for t, b, bl, a, al, kind in rows:
            if not (t_need <= t <= t_need + T1_MAX_WAIT):
                continue
            if flip[k]:
                b, a = 1 - a, 1 - b
                bl, al = ([(1 - p, q) for p, q in al],
                          [(1 - p, q) for p, q in bl])
            if u["side"] == "YES":
                levels = [(round(1 - p, 4), q) for p, q in
                          sorted(bl, key=lambda x: -x[0])]
            else:
                levels = sorted(al, key=lambda x: x[0])
            cands.append((t - u["t"], "T1_tape", levels, kind, b, a))
    for t, b, a, kind in t2.get(u["slug"], []):
        if t_need <= t <= t_need + T2_MAX_WAIT:
            px = round(1 - b, 4) if u["side"] == "YES" else a
            cands.append((t - u["t"], "T2_botlog", [(px, None)], kind, b, a))
    for dt_s, b, a in mo.get(u.get("order_id"), []):
        if lat <= dt_s <= lat + T2_MAX_WAIT:
            px = round(1 - b, 4) if u["side"] == "YES" else a
            cands.append((dt_s, "T2_botlog", [(px, None)], "FILL_MARKOUT",
                          b, a))
    if not cands:
        return None
    dt_s, tier, levels, kind, b, a = min(cands, key=lambda c: c[0])
    return {"tier": tier, "obs_after_s": round(dt_s, 2), "levels": levels,
            "depth_kind": kind if tier == "T1_tape" else "none",
            "yes_bid": b, "yes_ask": a, "src_kind": kind}


def taker_leg(u, q, theta=THETA, rounding="half_even"):
    """Buy u['unit_qty'] of the opposite side by walking q['levels'].
    Returns (filled qty, cost of filled contracts, fee, top px)."""
    need = u["unit_qty"]
    got, cost, used = 0.0, 0.0, []
    for px, size in q["levels"]:
        if need - got <= 1e-9:
            break
        take = need - got if size is None else min(need - got, float(size))
        if take <= 0:
            continue
        got += take
        cost += take * px
        used.append((px, take))
    f = walk_fee(used, theta, rounding) if used else 0.0
    return got, cost, f, (q["levels"][0][0] if q["levels"] else None), used


def evaluate(u, q, rebate, margin=None, theta=THETA, rounding="half_even"):
    """Value of the unit under taker completion (SIMULATED leg). With a
    margin the unit is taken only if fee-adjusted pair cost per contract
    <= 1 - margin; otherwise its maker-only fate stands."""
    if q is None or u["maker_pnl"] is None:
        return None
    got, cost, f, top, used = taker_leg(u, q, theta, rounding)
    if got <= 0:
        return {"taken": False, "pnl": u["maker_pnl"], "fee": 0.0,
                "rebate": 0.0, "filled": 0.0}
    net_fee = f * (1 - (0.70 if rebate else 0.0))
    pair_cost = u["px"] + (cost + net_fee) / got
    if margin is not None and pair_cost > 1 - margin + 1e-12:
        return {"taken": False, "pnl": u["maker_pnl"], "fee": 0.0,
                "rebate": 0.0, "filled": 0.0, "pair_cost": pair_cost}
    rem = u["unit_qty"] - got
    pnl = got * (1 - u["px"]) - cost - net_fee + \
        rem * (u["side_payout"] - u["px"])
    return {"taken": True, "pnl": pnl, "fee": f,
            "rebate": f - net_fee, "filled": got, "unfilled": rem,
            "pair_cost": pair_cost, "gross_pair": u["px"] + cost / got}


# ------------------------------------------------------------ statistics
def boot(rows, val, wkey="unit_qty", n=4000, seed=7):
    """Per-contract mean of val (sum val / sum qty), 95% CI by resampling
    MARKETS (fills in one game are not independent)."""
    rows = [r for r in rows if val(r) is not None]
    if not rows:
        return None
    by = collections.defaultdict(list)
    for r in rows:
        by[r["slug"]].append(r)
    mk = list(by)
    tot = lambda rs: (sum(val(r) for r in rs), sum(r[wkey] for r in rs))
    v, w = tot(rows)
    rnd = random.Random(seed)
    sims = []
    for _ in range(n):
        vv = ww = 0.0
        for _ in mk:
            a, b = tot(by[rnd.choice(mk)])
            vv += a
            ww += b
        if ww > 0:
            sims.append(vv / ww)
    sims.sort()
    return {"per_contract": round(v / w, 4) if w else None,
            "ci95": [round(sims[int(0.025 * len(sims))], 4),
                     round(sims[int(0.975 * len(sims)) - 1], 4)],
            "total_usd": round(v, 3), "contracts": round(w, 2),
            "units": len(rows), "markets": len(mk)}


def per_unit(rows, val):
    rows = [r for r in rows if val(r) is not None]
    if not rows:
        return None
    s = sum(val(r) for r in rows)
    return round(s / len(rows), 4)


# ------------------------------------------------------------------ main
def main():
    fills = load_fills()
    settle = load_settle([f["slug"] for f in fills])
    units = units_from_fills(fills, settle)
    keys_needed = {key(u["slug"]) for u in units}
    t1 = load_t1(keys_needed)
    t2 = load_t2()
    mo = load_markouts()
    flip = tape_orientation(t1, t2, fills)

    # reconciliation: unit values sum to the fills' settled P&L
    mk_pnl = collections.defaultdict(float)
    for f in fills:
        s = settle.get(f["slug"])
        if s is not None:
            pay = s if f["side"] == "YES" else 1 - s
            mk_pnl[f["slug"]] += f["qty"] * (pay - f["px"])
    recon = {"fills_settled_pnl": round(sum(mk_pnl.values()), 4),
             "units_maker_pnl": round(sum(u["maker_pnl"] for u in units
                                          if u["maker_pnl"] is not None), 4)}

    lats = {}
    for u in units:
        u["q"] = {}
        for L in LAT:
            u["q"][str(L)] = opposite_quote(u, L, t1, flip, t2, mo)
        late = u.get("seen_late_s")
        u["real_lat"] = None if late is None else round(late + ACK_S, 2)
        u["q"]["real"] = None if late is None else \
            opposite_quote(u, late + ACK_S, t1, flip, t2, mo)

    # OPTIMISTIC BOUND: the opposite ask in the bot's book just BEFORE the
    # fill (FILL_MARKOUT book_before), as if it were still there at the
    # fill instant. Not executable in general: our fill usually means the
    # touch in front of us was just consumed.
    for u in units:
        bb = BEFORE.get(u.get("order_id"))
        if bb:
            b, a, age = bb
            px = round(1 - b, 4) if u["side"] == "YES" else a
            u["q"]["prefill_bound"] = {
                "tier": "T2_prefill_bound", "obs_after_s": -(age or 0),
                "levels": [(px, None)], "depth_kind": "none",
                "yes_bid": b, "yes_ask": a, "src_kind": "book_before"}
        else:
            u["q"]["prefill_bound"] = None

    variants = [("always", None)] + [("m%02d" % int(m * 100), m)
                                     for m in (0.0, 0.01, 0.03)]
    scopes = {"four_sport": lambda u: u["sport"] in FOUR,
              "other": lambda u: u["sport"] not in FOUR,
              "all": lambda u: True}
    res = {"labels": {
        "maker_only": "SETTLED/REALIZED: real fills valued at public "
                      "settlement (FIFO-attributed to opening fills)",
        "taker": "SIMULATED taker leg on recorded tape (T1) or bot-logged "
                 "book (T2); fee from published formula; not a fill"},
        "inputs": {"fills": len(fills), "units": len(units),
                   "units_settled": sum(1 for u in units
                                        if u["maker_pnl"] is not None),
                   "tape_markets": sorted(k for k in t1),
                   "tape_orientation_flipped": flip},
        "reconciliation": recon, "by_latency": {}}

    for L in [str(x) for x in LAT] + ["real", "prefill_bound"]:
        lat_out = {}
        for sc, pred in scopes.items():
            base = [u for u in units if pred(u) and u["maker_pnl"] is not None]
            cov = [u for u in base if u["q"].get(L) is not None]
            row = {"units_settled": len(base),
                   "contracts_settled": round(sum(u["unit_qty"] for u in base), 2),
                   "units_with_book": len(cov),
                   "contracts_with_book": round(sum(u["unit_qty"] for u in cov), 2),
                   "tiers": dict(collections.Counter(
                       u["q"][L]["tier"] for u in cov)),
                   "maker_only_all_settled": boot(base, lambda u: u["maker_pnl"]),
                   "maker_only_covered": boot(cov, lambda u: u["maker_pnl"]),
                   "maker_only_covered_per_unit": per_unit(
                       cov, lambda u: u["maker_pnl"]),
                   "policies": {}}
            # frequency of fee-safe completion (no rebate / rebate)
            fr = {}
            for reb in (False, True):
                pcs = [evaluate(u, u["q"][L], reb) for u in cov]
                pcs = [p for p in pcs if p and p.get("taken")]
                n = len(pcs)
                fr["rebate" if reb else "no_rebate"] = {
                    "n": n,
                    "lt_1.00": sum(1 for p in pcs if p["pair_cost"] < 1 - 1e-12),
                    "le_0.99": sum(1 for p in pcs if p["pair_cost"] <= 0.99 + 1e-12),
                    "le_0.97": sum(1 for p in pcs if p["pair_cost"] <= 0.97 + 1e-12),
                    "median_pair_cost": (sorted(p["pair_cost"] for p in pcs)
                                         [n // 2] if n else None),
                    "median_gross_pair_before_fee": (sorted(
                        p["gross_pair"] for p in pcs)[n // 2] if n else None),
                    "fully_filled_at_recorded_depth": sum(
                        1 for p in pcs if p.get("unfilled", 0) <= 1e-9)}
            row["fee_safe_frequency"] = fr
            for vname, m in variants:
                for reb in (False, True):
                    nm = "%s_%s" % (vname, "rebate70" if reb else "norebate")
                    ev = {id(u): evaluate(u, u["q"][L], reb, m) for u in cov}
                    tak = sum(1 for u in cov if ev[id(u)] and ev[id(u)]["taken"])
                    row["policies"][nm] = {
                        "taken_units": tak,
                        "result": boot(cov, lambda u: ev[id(u)]["pnl"]),
                        "per_unit": per_unit(cov, lambda u: ev[id(u)]["pnl"]),
                        "diff_vs_maker": boot(cov, lambda u: ev[id(u)]["pnl"]
                                              - u["maker_pnl"]),
                        "fees_usd": round(sum(ev[id(u)]["fee"] for u in cov), 3),
                        "rebate_usd_assumed": round(sum(ev[id(u)]["rebate"]
                                                        for u in cov), 3)}
            # residual loss avoided (always-take, no rebate)
            res_units = [u for u in cov if u["unpaired_q"] > 1e-9]
            row["residual_units"] = {
                "units": len(res_units),
                "maker_resid_pnl_usd": round(sum(u["maker_resid_pnl"]
                                                 for u in res_units), 3),
                "maker_pair_pnl_usd_all_covered": round(
                    sum(u["maker_pair_pnl"] for u in cov), 3)}
            # sensitivity: engine rounding (ceil) and Tier-1 theta
            sens = {}
            for nm, th, rd in (("ceil_0.0695", THETA, "ceil"),
                               ("halfeven_0.095", THETA_TIER1, "half_even")):
                ev = {id(u): evaluate(u, u["q"][L], False, None, th, rd)
                      for u in cov}
                sens[nm] = boot(cov, lambda u: ev[id(u)]["pnl"])
            row["sensitivity_always_norebate"] = sens
            lat_out[sc] = row
        res["by_latency"][L] = lat_out

    # decomposition of the maker-only result (all settled units) and the
    # break-even unpaired share against the SIMULATED taker cost
    dec = {}
    for sc, pred in scopes.items():
        us = [u for u in units if pred(u) and u["maker_pnl"] is not None]
        pq = sum(u["paired_q"] for u in us)
        rq = sum(u["unpaired_q"] for u in us)
        pp = sum(u["maker_pair_pnl"] for u in us)
        rp = sum(u["maker_resid_pnl"] for u in us)
        pi = pp / pq if pq else None
        R = rp / rq if rq else None
        T = (res["by_latency"]["2.0"][sc]["policies"]["always_norebate"]
             ["result"] or {}).get("per_contract")
        TR = (res["by_latency"]["2.0"][sc]["policies"]["always_rebate70"]
              ["result"] or {}).get("per_contract")
        be = lambda t: None if None in (pi, R, t) or pi == R else \
            round((pi - t) / (pi - R), 3)
        dec[sc] = {"opening_contracts": round(pq + rq, 2),
                   "paired_contracts": round(pq, 2),
                   "unpaired_contracts": round(rq, 2),
                   "unpaired_share": round(rq / (pq + rq), 3) if pq + rq else None,
                   "pair_pnl_usd": round(pp, 3),
                   "pair_pnl_per_pair": None if pi is None else round(pi, 4),
                   "resid_pnl_usd": round(rp, 3),
                   "resid_pnl_per_unpaired_contract": None if R is None else round(R, 4),
                   "resid_ci95": (boot([u for u in us if u["unpaired_q"] > 1e-9],
                                       lambda u: u["maker_resid_pnl"],
                                       wkey="unpaired_q") or {}).get("ci95"),
                   "taker_cost_per_contract_L2_norebate": T,
                   "taker_cost_per_contract_L2_rebate70": TR,
                   "breakeven_unpaired_share_norebate": be(T),
                   "breakeven_unpaired_share_rebate70": be(TR)}
    res["maker_decomposition_settled"] = dec

    # per-unit table for the four sports
    tab = []
    for u in sorted(units, key=lambda r: r["t"]):
        if u["sport"] not in FOUR:
            continue
        r = {"t": dt.datetime.fromtimestamp(u["t"], dt.timezone.utc)
             .strftime("%Y-%m-%dT%H:%M:%SZ"), "slug": u["slug"],
             "side": u["side"], "px": u["px"], "qty": u["unit_qty"],
             "paired_q": round(u["paired_q"], 3),
             "unpaired_q": u["unpaired_q"], "settle_yes": u["settle_yes"],
             "maker_pnl_settled": None if u["maker_pnl"] is None
             else round(u["maker_pnl"], 4),
             "completers": u["completers"], "seen_late_s": u["seen_late_s"]}
        for L in [str(x) for x in LAT] + ["real", "prefill_bound"]:
            q = u["q"].get(L)
            e = evaluate(u, q, False)
            er = evaluate(u, q, True)
            r["L" + L] = None if q is None else {
                "tier": q["tier"], "obs_after_s": q["obs_after_s"],
                "opp_levels": q["levels"][:3],
                "pair_cost_incl_fee": None if not e else round(e.get("pair_cost", 0), 4),
                "taker_pnl": None if not e else round(e["pnl"], 4),
                "taker_pnl_rebate70": None if not er else round(er["pnl"], 4),
                "unfilled_at_depth": None if not e else e.get("unfilled")}
        tab.append(r)
    res["four_sport_units"] = tab

    # all units in compact form
    res["all_units_compact"] = [
        [dt.datetime.fromtimestamp(u["t"], dt.timezone.utc)
         .strftime("%Y-%m-%dT%H:%M:%SZ"), u["slug"], u["side"], u["px"],
         round(u["unit_qty"], 3), round(u["paired_q"], 3),
         None if u["maker_pnl"] is None else round(u["maker_pnl"], 4),
         {L: (None if u["q"].get(L) is None else
              [u["q"][L]["tier"], u["q"][L]["obs_after_s"],
               u["q"][L]["levels"][0][0]])
          for L in [str(x) for x in LAT] + ["real", "prefill_bound"]}]
        for u in sorted(units, key=lambda r: r["t"])]
    res["all_units_fields"] = ["t", "slug", "side", "px", "unit_qty",
                               "paired_q", "maker_pnl_settled",
                               "opp_quote_by_latency[tier, s_after, top_px]"]
    json.dump(res, open(OUT, "w"), indent=1, sort_keys=False, default=str)
    print(json.dumps({"inputs": res["inputs"], "recon": recon}, indent=1,
                     default=str))
    for L in res["by_latency"]:
        for sc in ("four_sport", "other", "all"):
            r = res["by_latency"][L][sc]
            p = r["policies"]
            print("L=%s %-10s units %d/%d cov | maker %s | always %s | always+reb %s | m00 %s | m03 %s | freq %s" % (
                L, sc, r["units_with_book"], r["units_settled"],
                (r["maker_only_covered"] or {}).get("per_contract"),
                (p["always_norebate"]["result"] or {}).get("per_contract"),
                (p["always_rebate70"]["result"] or {}).get("per_contract"),
                (p["m00_norebate"]["result"] or {}).get("per_contract"),
                (p["m03_norebate"]["result"] or {}).get("per_contract"),
                r["fee_safe_frequency"]["no_rebate"]))


if __name__ == "__main__":
    main()
