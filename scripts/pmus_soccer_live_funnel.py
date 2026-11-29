"""LIVE soccer candidate funnel (read-only public GETs; no orders, no keys).

For every soccer full-time-winner outcome market on the US venue that is
live or kicks off within the window, the FIRST gate it fails, in order:

  1 league          league in the allowlist (default: every league in the
                    verified table) 
  2 settlement      the market's own record states regulation-time
                    settlement (pmus_soccer_integration.settlement_basis)
  3 orientation     sides say which instrument is YES; one leg per market
  4 mapped          all THREE legs of the match resolve internationally
                    (resolve_three_way_strict: codes, names, kick-off)
  5 guard           three-way guard clean on the live international books
                    (fresh, legs <= 5c, sum within 0.04)
  6 us_book         US book open and two-sided
  7 band            production bid (one tick behind the touch) inside
                    0.20-0.92 on at least one side
  8 edge            international mid - production bid >= 2c on an in-band
                    side
  PASS              quotable now; with where the highest 2c-edge bid sits
                    against the US best bid (k ticks behind; <= 0 = at or
                    inside the touch) and whether the US spread is >= 3c
                    (the opportunistic filter's condition)

A snapshot: gate 5 has no hold or settling window (a live engine also
applies BreakHold and the 10 s settled band), so PASS here is an upper
bound on what the engine would quote.

usage: python3 scripts/pmus_soccer_live_funnel.py [--leagues a,b,c]
       [--back-h 3] [--ahead-h 6] [--out PREFIX]
"""
import json
import sys
import time
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import pmus_soccer_integration as SI  # noqa: E402

UA = {"User-Agent": "research-client"}
TICK, EDGE = D("0.01"), D("0.02")
PX_MIN, PX_MAX = D("0.20"), D("0.92")
ORDER = ("league", "settlement", "orientation", "mapped", "guard",
         "us_book", "band", "edge", "PASS")


def get(url, tries=2):
    err = None
    for _ in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310
                return json.load(r)
        except Exception as exc:                         # noqa: BLE001
            err = exc
            time.sleep(0.5)
    raise err


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def us_events(lo, hi):
    out, off = {}, 0
    while off <= 4000:
        d = get("https://gateway.polymarket.us/v1/events?active=true"
                "&closed=false&categories=sports&limit=200&offset=%d"
                "&startDateMin=%s&startDateMax=%s" % (off, iso(lo), iso(hi)))
        ev = d.get("events") or []
        for e in ev:
            out[e.get("slug")] = e
        off += 200
        if len(ev) < 200:
            break
    return list(out.values())


def gamma(path):
    return get("https://gamma-api.polymarket.com" + path)


def intl_top(tok):
    t = time.time()
    b = get("https://clob.polymarket.com/book?token_id=" + tok)
    bids = [D(x["price"]) for x in b.get("bids") or []]
    asks = [D(x["price"]) for x in b.get("asks") or []]
    return {"bid": max(bids) if bids else None,
            "ask": min(asks) if asks else None, "t": t}


def us_top(slug):
    d = get("https://gateway.polymarket.us/v1/markets/%s/book" % slug)[
        "marketData"]
    bids = [D(str(x["px"]["value"])) for x in d.get("bids") or []]
    asks = [D(str(x["px"]["value"])) for x in d.get("offers") or []]
    return {"bid": max(bids) if bids else None,
            "ask": min(asks) if asks else None, "state": d.get("state")}


_SETTLE = ("type_", "market_type", "outcomes_not", "no_settlement",
           "settlement_", "draw_rule", "postponement", "no_market_record")


def match_rows(ev, allow, now):
    ms = [m for m in ev.get("markets") or []
          if str(m.get("sportsMarketType") or "") == SI.US_TYPE
          and not m.get("closed")]
    rows = []
    if not ms:
        return rows
    lg = ev["slug"].split("-")[0]
    start = SI._ts(ms[0].get("gameStartTime"))
    base = {"league": lg, "match": ev["slug"],
            "phase": "inplay" if start is not None and start <= now
            else "pregame"}
    if lg not in allow:
        return [dict(base, slug=m["slug"], fail="league",
                     why="not_in_verified_table"
                     if lg not in SI.LEAGUE_CODES else "not_allowlisted")
                for m in ms]
    res = {}
    for m in ms:
        try:
            res[m["slug"]] = SI.resolve_three_way_strict(
                gamma, m["slug"], m, leagues=allow)
        except Exception as exc:                         # noqa: BLE001
            res[m["slug"]] = (None, "lookup_error:%s" % type(exc).__name__)
    all3 = len(ms) == 3 and all(t for t, _w in res.values())
    legs, v = None, None
    if all3:
        try:
            order = sorted(ms, key=lambda m: ("home", "draw", "away").index(
                SI.leg_of(m)[0]["leg"]))
            legs = [intl_top(res[m["slug"]][0]) for m in order]
            v = SI.three_way_guard(legs, now=time.time(),
                                   max_spread=SI.MAX_LEG_SPREAD)
            legs = {m["slug"]: lg_ for m, lg_ in zip(order, legs)}
        except Exception as exc:                         # noqa: BLE001
            v = {"ok": False, "why": "intl_book_error:%s"
                 % type(exc).__name__}
    for m in ms:
        r = dict(base, slug=m["slug"])
        tok, why = res[m["slug"]]
        if tok is None and why.startswith(_SETTLE):
            rows.append(dict(r, fail="settlement", why=why))
            continue
        if tok is None and (why.startswith(("orientation", "reversed"))
                            or why in ("side_unparsed", "slug_unparsed",
                                       "draw_market_has_team",
                                       "team_abbr_mismatch",
                                       "team_unreadable",
                                       "draw_question_mismatch",
                                       "team_question_says_draw",
                                       "team_not_in_question",
                                       "sides_name_different_teams")):
            rows.append(dict(r, fail="orientation", why=why))
            continue
        if not all3:
            rows.append(dict(r, fail="mapped", why=why if tok is None
                             else "sibling_leg_unmapped"))
            continue
        if not v["ok"]:
            rows.append(dict(r, fail="guard", why=v["why"]))
            continue
        try:
            u = us_top(m["slug"])
        except Exception as exc:                         # noqa: BLE001
            rows.append(dict(r, fail="us_book", why="error:%s"
                             % type(exc).__name__))
            continue
        if u["state"] not in (None, "MARKET_STATE_OPEN") or \
                u["bid"] is None or u["ask"] is None or u["ask"] <= u["bid"]:
            rows.append(dict(r, fail="us_book", why=str(
                u["state"]).replace("MARKET_STATE_", "") if u["state"] not in
                (None, "MARKET_STATE_OPEN") else "one_sided"))
            continue
        it = legs[m["slug"]]
        fair = (it["bid"] + it["ask"]) / 2
        sides = []
        for side in ("YES", "NO"):
            fs = fair if side == "YES" else 1 - fair
            bid = u["bid"] if side == "YES" else 1 - u["ask"]
            px = bid - TICK
            ps = ((fs - EDGE) / TICK).to_integral_value(
                rounding="ROUND_FLOOR") * TICK
            sides.append({"side": side, "px": px, "edge": fs - px,
                          "in_band": PX_MIN <= px <= PX_MAX,
                          "k": int(((bid - ps) / TICK).to_integral_value())})
        r.update(us_spread=str(u["ask"] - u["bid"]),
                 intl_spread=str(it["ask"] - it["bid"]),
                 wide_3c=u["ask"] - u["bid"] >= D("0.03"))
        band = [x for x in sides if x["in_band"]]
        if not band:
            rows.append(dict(r, fail="band", why="both_sides_out_of_band"))
            continue
        good = [x for x in band if x["edge"] >= EDGE]
        best = max(band, key=lambda x: x["edge"])
        if not good:
            rows.append(dict(r, fail="edge", why="best_edge_%sc" % (
                (best["edge"] * 100).quantize(D("0.1"))), k=best["k"]))
            continue
        g = max(good, key=lambda x: x["edge"])
        rows.append(dict(r, fail="PASS", why="quotable", side=g["side"],
                         px=str(g["px"]), edge=str(g["edge"]), k=g["k"]))
    return rows


def main(argv):
    opt = {argv[i]: argv[i + 1] for i in range(len(argv) - 1)
           if argv[i].startswith("--")}
    now = time.time()
    allow = set(x.strip() for x in opt["--leagues"].split(",")) \
        if "--leagues" in opt else set(SI.LEAGUE_CODES)
    evs = us_events(now - float(opt.get("--back-h", 3)) * 3600,
                    now + float(opt.get("--ahead-h", 6)) * 3600)
    evs = [e for e in evs if any(
        str(m.get("sportsMarketType") or "") == SI.US_TYPE
        for m in e.get("markets") or [])]
    rows = []
    with ThreadPoolExecutor(8) as pool:
        for rr in pool.map(lambda e: match_rows(e, allow, now), evs):
            rows += rr
    tot = Counter(r["fail"] for r in rows)
    by = defaultdict(Counter)
    why = defaultdict(Counter)
    for r in rows:
        by[r["league"]][r["fail"]] += 1
        why[r["fail"]][r["why"]] += 1
    cum, left = [], len(rows)
    for st in ORDER[:-1]:
        left -= tot.get(st, 0)
        cum.append((st, tot.get(st, 0), left))
    ps = [r for r in rows if r["fail"] == "PASS"]
    kpos = Counter("<=0" if r["k"] <= 0 else str(r["k"]) if r["k"] <= 2
                   else "3+" for r in ps)
    edge_k = Counter("<=0" if r["k"] <= 0 else str(r["k"]) if r["k"] <= 3
                     else "4+" for r in rows if r["fail"] == "edge")
    stamp = iso(now)
    lines = ["LIVE soccer funnel %s (snapshot; read-only). Outcome markets "
             "live or kicking off within the window: %d (matches %d; "
             "in play %d, pre-game %d)" % (
                 stamp, len(rows), len({r["match"] for r in rows}),
                 sum(1 for r in rows if r["phase"] == "inplay"),
                 sum(1 for r in rows if r["phase"] == "pregame"))]
    for st, n, lf in cum:
        lines.append("  fail %-12s %4d   remaining %4d   %s" % (
            st, n, lf, dict(why[st].most_common(4))))
    lines.append("  PASS %d: 2c-edge bid position vs US touch %s; US spread "
                 ">= 3c on %d" % (len(ps), dict(kpos),
                                  sum(1 for r in ps if r.get("wide_3c"))))
    lines.append("  edge failures: where fair-2c sits (ticks behind the US "
                 "bid) %s" % dict(edge_k))
    lines.append("  %-7s %s" % ("league", " ".join("%11s" % s for s in ORDER)))
    for lg, c in sorted(by.items(), key=lambda kv: -sum(kv[1].values())):
        lines.append("  %-7s %s" % (lg, " ".join(
            "%11d" % c.get(s, 0) for s in ORDER)))
    for r in ps:
        lines.append("  pass %s %s px %s edge %s k %s us_spread %s %s" % (
            r["slug"], r["side"], r["px"], r["edge"], r["k"],
            r["us_spread"], r["phase"]))
    out = opt.get("--out")
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        with open(out + ".txt", "a") as fh:
            fh.write("\n".join(lines) + "\n\n")
        with open(out + ".jsonl", "a") as fh:
            fh.write(json.dumps({
                "t": stamp, "markets": len(rows), "totals": dict(tot),
                "by_league": {k: dict(v) for k, v in by.items()},
                "why": {k: dict(v) for k, v in why.items()},
                "pass": ps, "pass_k": dict(kpos),
                "edge_fail_k": dict(edge_k)}, default=str) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main(sys.argv[1:])
