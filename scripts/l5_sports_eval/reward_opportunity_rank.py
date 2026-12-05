#!/usr/bin/env python3
"""Fresh sports opportunities ranked by CONSERVATIVE net $ per capital-hour
(5 Dec 2026, issue #251 review). Keyless public GETs + offline arithmetic.

    python3 -I reward_opportunity_rank.py fetch SLATE_JSON OUT_JSONL [MAX_BOOKS]
    python3 reward_opportunity_rank.py rank OUT_JSONL OUT_JSON

fetch: /v1/incentives?symbols= for every market of every event on the
slate (coverage_discovery.py output) that is live or starts within 6 h,
then one /v1/markets/{slug}/book per market with a paying liquidity period
now (live period of a live event; day_of within 6 h of start), highest pool
rate first, at most MAX_BOOKS. Requests paced at 1.2 s. No credentials, no
orders.

rank: per market, EXPECTED reward of a 1-share bid at each touch
(src/pmus_reward_allocation: venue walk to Target Size, DF, Max Spread on
size-adjusted prices, per-side normalisation; per-side budget = pool /
period seconds / markets of the event in the programme), x the INV-R
policy's resting side-hours per operated hour; trading economics per family
from the 5 Dec whole-position replay (reports/evidence/
sports_reward_refresh_20261205/inventory_policy.json, INV-R|full: matched-
pair $/h, residual (adverse selection) $/h, fees $0 measured); capital = $1
resting collateral + the family's max residual. Conservative net uses the
reward at the backtest's lower bound (x0.56) and only when the account's
UTC day would clear $1 at that bound, plus the trading net's 90% CI lower
bound. EXPECTED != credited; modelled != realized.
"""
import json
import os
import statistics
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone

BASE = "https://gateway.polymarket.us"
MIN_FAMILY_MARKETS = 8
REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")


def get(path):
    last = None
    for k in range(4):
        try:
            d = json.loads(urllib.request.urlopen(BASE + path,
                                                  timeout=20).read())
            time.sleep(1.2)
            return d
        except Exception as e:  # noqa: BLE001
            last = str(e)[:80]
            time.sleep(4 * (k + 1))
    return {"_err": last}


def ts(s):
    if not s:
        return None
    x = str(s).strip().replace(" ", "T").replace("Z", "+00:00")
    if x.endswith("+00"):
        x += ":00"
    try:
        d = datetime.fromisoformat(x)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def fetch(slate_fn, out_fn, max_books):
    slate = json.load(open(slate_fn))
    now = datetime.now(timezone.utc)
    ev_of, start_of, live_of = {}, {}, {}
    for lg, evs in slate["events"].items():
        for e in evs:
            st = ts(e["start"])
            if e.get("ended") or st is None:
                continue
            if not (e.get("live") or now <= st <= now + timedelta(hours=6)
                    or st <= now):
                continue
            for m in e["markets"]:
                ev_of[m], start_of[m], live_of[m] = e["slug"], e["start"], \
                    bool(e.get("live"))
    slugs = sorted(ev_of)
    out = open(out_fn, "a")
    progs = {}
    for i in range(0, len(slugs), 20):
        ch = slugs[i:i + 20]
        d = get("/v1/incentives?" + "&".join(
            "symbols=" + urllib.parse.quote(s, safe="") for s in ch))
        for p in (d or {}).get("programs") or []:
            if isinstance(p, dict) and p.get("marketSlug"):
                progs[p["marketSlug"]] = p
    out.write(json.dumps({"kind": "slate", "t": time.time(),
                          "markets": len(slugs), "with_programme": len(progs),
                          "event_of": ev_of, "start_of": start_of,
                          "live_of": live_of}) + "\n")
    out.write(json.dumps({"kind": "incentives", "t": time.time(),
                          "programs": progs}) + "\n")
    cand = []
    for s, p in progs.items():
        st = ts(start_of.get(s))
        for tp in p.get("timePeriods") or []:
            if tp.get("programType") not in (None, "liquidityProgram") or \
                    tp.get("status", "active") != "active":
                continue
            per = tp.get("period")
            ok = (per == "live" and (live_of.get(s) or (st and st <= now))) \
                or (per == "day_of" and st and st - timedelta(hours=6)
                    <= now < st) \
                or per in ("daily", "daily_event")
            if ok:
                cand.append((float(tp.get("rewardPool") or 0), s))
    cand.sort(reverse=True)
    seen = []
    for _, s in cand:
        if s not in seen:
            seen.append(s)
    for s in seen[:max_books]:
        b = get("/v1/markets/%s/book" % urllib.parse.quote(s))
        out.write(json.dumps({"kind": "book", "t": time.time(), "slug": s,
                              "book": b}) + "\n")
        out.flush()
    out.close()
    print("markets", len(slugs), "programmes", len(progs), "paying_now",
          len(seen), "books", min(len(seen), max_books))


def family(slug):
    p = slug.split("-")
    pre, lg = p[0], (p[1] if len(p) > 1 else "")
    if pre == "tsc":
        return "TT props: totals"
    if pre == "astatc" and lg.startswith("setka"):
        return "TT props: set winners"
    if lg in ("atp", "wta"):
        return "tennis ATP/WTA"
    if lg.startswith("itf"):
        return "tennis ITF"
    if lg == "utr":
        return "tennis UTR"
    if lg in ("atpdb", "wtadb"):
        return "tennis doubles"
    if lg.startswith("setka") or lg == "wtt":
        return "TT moneyline"
    return "other:%s-%s" % (pre, lg)


def live_period_medians():
    """Median live-period length (event start -> market end) per family from
    our own venue rows (rows_116), the only measured period ends we hold."""
    import csv
    v = defaultdict(list)
    for r in csv.DictReader(open(os.path.join(
            REPO, "analysis/l5/sports/reward_grouping_20261202/"
                  "rows_116.csv"))):
        if r["period"] != "live" or not r["event_start"] or \
                not r["market_end"]:
            continue
        s = (ts(r["market_end"]) - ts(r["event_start"])).total_seconds()
        if s > 0:
            v[family(r["marketSlug"])].append(s)
    return {k: statistics.median(x) for k, x in v.items()}


def rank(in_fn, out_fn):
    sys.path.insert(0, REPO)
    from src import pmus_reward_allocation as RA
    from src import pmus_sports_rewards as SR
    recs = [json.loads(ln) for ln in open(in_fn)]
    slate = [r for r in recs if r["kind"] == "slate"][-1]
    progs = [r for r in recs if r["kind"] == "incentives"][-1]["programs"]
    books = {r["slug"]: r for r in recs if r["kind"] == "book"}
    t_fetch = max(r["t"] for r in recs)
    now = datetime.fromtimestamp(t_fetch, timezone.utc)
    inv = json.load(open(os.path.join(
        REPO, "reports/evidence/sports_reward_refresh_20261205/"
              "inventory_policy.json")))["groups"]
    per_live = live_period_medians()
    pooled = inv["ALL eligible sports"]["INV-R|full"]
    by_prog_event = defaultdict(set)
    for s, p in progs.items():
        for tp in p.get("timePeriods") or []:
            by_prog_event[(tp.get("programId"),
                           slate["event_of"].get(s))].add(s)
    rows = []
    for s, br in books.items():
        p = progs.get(s) or {}
        md = (br.get("book") or {}).get("marketData") or br.get("book") or {}
        bids, asks = SR.book_sides(md)
        st = ts(slate["start_of"].get(s))
        fm = family(s)
        best = None
        for tp in p.get("timePeriods") or []:
            per = tp.get("period")
            if per == "live":
                T = per_live.get(fm) or per_live.get("ALL")
                basis = "median live length, own rows" if T else None
                if not T:
                    T, basis = 9000.0, "ASSUMED 2.5 h (no measured family)"
            else:
                T, basis = RA.PERIOD_FIXED_S.get(per), "fixed"
            if not T:
                continue
            live_now = slate["live_of"].get(s) or (st and st <= now)
            paying = (per == "live" and live_now) or (
                per == "day_of" and st and st - timedelta(hours=6) <= now
                < st) or per in ("daily", "daily_event")
            if not paying:
                continue
            ms = tp.get("maxSpread")
            terms = RA.ProgramTerms(
                tp.get("programId"), float(tp.get("rewardPool") or 0), T,
                float(tp.get("discountFactor")), float(tp.get("targetSize")),
                float(ms) if ms else None, 0.01, per)
            n_ev = len(by_prog_event[(tp.get("programId"),
                                      slate["event_of"].get(s))]) or 1
            own_b = [(bids[0][0], 1.0)] if bids else []
            own_a = [(asks[0][0], 1.0)] if asks else []
            al = RA.snapshot_allocation(bids, asks, own_b, own_a, terms,
                                        own_in_public=False)
            usd_h = {}
            for mode, n in (("market", 1), ("event", n_ev)):
                usd_h[mode] = 3600.0 * RA.budget_per_side_second(terms, n) \
                    * (al["bid_share"] + al["ask_share"])
            cand = {"programId": tp.get("programId"), "period": per,
                    "pool": terms.pool_usd, "period_s": T,
                    "period_basis": basis, "n_event": n_ev,
                    "target": terms.target_size, "df": terms.discount_factor,
                    "max_spread": terms.max_spread,
                    "bid_share": al["bid_share"], "ask_share": al["ask_share"],
                    "forfeited": al["forfeited"],
                    "reward_usd_h_two_sided_quote_market": usd_h["market"],
                    "reward_usd_h_two_sided_quote_event": usd_h["event"]}
            if best is None or usd_h["event"] > \
                    best["reward_usd_h_two_sided_quote_event"]:
                best = cand
        if best is None:
            continue
        g = (inv.get(fm) or {}).get("INV-R|full")
        row = {"slug": s, "family": fm, **best,
               "bid": bids[0][0] if bids else None,
               "ask": asks[0][0] if asks else None}
        if g:
            # reward per operated hour = per-two-sided-quote-hour rate x the
            # INV-R policy's resting side-hours per operated hour / 2 sides
            rew_h = best["reward_usd_h_two_sided_quote_event"] * \
                g["rest_side_h"] / 2.0
            ci_lo = g["ci"][0] - (g.get("reward_usd_h") or 0.0)
            basis = "family"
            if g["markets"] < MIN_FAMILY_MARKETS:
                # the refresh pre-registration's 8-market minimum: a family
                # CI from 1-3 markets is not a lower bound; take the worse of
                # it and the pooled all-sports INV-R bound
                ci_lo = min(ci_lo, pooled["ci"][0] -
                            (pooled.get("reward_usd_h") or 0.0))
                basis = "min(family, pooled all sports): family n<%d" % \
                    MIN_FAMILY_MARKETS
            cap = 1.0 + float(g["max_resid"])
            row.update(
                reward_expected_usd_h=rew_h,
                matched_pair_usd_h=g["matched_usd_h"],
                adverse_selection_usd_h=-g["resid_usd_h"],
                fees_usd_h=g["fees_usd_h"], capital_usd=cap,
                trading_net_usd_h=g["matched_usd_h"] + g["resid_usd_h"]
                - g["fees_usd_h"],
                trading_net_ci_lo_usd_h=ci_lo, trading_bound_basis=basis,
                family_markets=g["markets"],
                family_op_h=g["op_h"])
            cen = RA.conservative_net_per_capital_hour(
                rew_h, g["matched_usd_h"], -g["resid_usd_h"],
                g["fees_usd_h"], cap, 1.0, True)
            row["central_net_usd_per_capital_hour"] = \
                cen["net_usd_per_capital_hour"]
            # conservative: trading at its CI lower bound, reward x0.56
            # only if the floor clears at that bound (checked below)
            row["_cons_parts"] = (rew_h, ci_lo, cap)
        else:
            # no tape for this family: the adverse selection at which the
            # opportunity would break even at the conservative reward bound
            # (two-sided 1-share quote resting the whole period)
            row["break_even_adverse_usd_h_two_sided_full_rest"] = 0.56 * \
                best["reward_usd_h_two_sided_quote_event"]
        rows.append(row)
    # the $1 floor at the lower bound. Live work is ONE market at a time, so
    # the floor is checked per market: its whole period quoted two-sided at
    # the lower bound must reach $1 on its own (other markets the same UTC
    # day could only help; not assumed). The all-markets total is reported.
    day_lower = sum(r["reward_usd_h_two_sided_quote_event"] * 0.56 *
                    r["period_s"] / 3600.0 for r in rows)
    floor_ok = day_lower >= 1.0
    for r in rows:
        r["period_reward_lower_usd"] = \
            r["reward_usd_h_two_sided_quote_event"] * 0.56 * \
            r["period_s"] / 3600.0
        r["floor_cleared_alone"] = r["period_reward_lower_usd"] >= 1.0
        if "_cons_parts" in r:
            rew_h, ci_lo, cap = r.pop("_cons_parts")
            c = RA.conservative_net_per_capital_hour(
                rew_h, ci_lo, 0.0, 0.0, cap, 0.56, r["floor_cleared_alone"])
            r["conservative_net_usd_h"] = c["net_usd_h"]
            r["conservative_net_usd_per_capital_hour"] = \
                c["net_usd_per_capital_hour"]
        else:
            r["conservative_net_usd_per_capital_hour"] = None
    rows.sort(key=lambda r: (r["conservative_net_usd_per_capital_hour"]
                             is None,
                             -(r["conservative_net_usd_per_capital_hour"]
                               or 0.0),
                             -r["reward_usd_h_two_sided_quote_event"]))
    out = {"fetched_utc": now.isoformat(), "markets_on_slate":
           slate["markets"], "with_programme": slate["with_programme"],
           "books": len(books), "ranked": len(rows),
           "day_reward_lower_all_ranked_usd": day_lower,
           "floor_cleared_at_lower_bound": floor_ok,
           "live_period_medians_s": per_live, "rows": rows,
           "label": "EXPECTED reward is not credited reward; modelled net is "
                    "not realized P&L"}
    json.dump(out, open(out_fn, "w"), indent=1, default=str)
    print("ranked", len(rows), "day_lower", round(day_lower, 3), "floor_ok",
          floor_ok)
    for r in rows[:25]:
        print("%-52s %-22s %-7s rew/h(q1,2s)=%.4f cons=%s cen=%s" % (
            r["slug"][:52], r["family"][:22], r["period"],
            r["reward_usd_h_two_sided_quote_event"],
            None if r["conservative_net_usd_per_capital_hour"] is None else
            "%.3f" % r["conservative_net_usd_per_capital_hour"],
            None if r.get("central_net_usd_per_capital_hour") is None else
            "%.3f" % r["central_net_usd_per_capital_hour"]))


if __name__ == "__main__":
    if sys.argv[1] == "fetch":
        fetch(sys.argv[2], sys.argv[3],
              int(sys.argv[4]) if len(sys.argv) > 4 else 60)
    else:
        rank(sys.argv[2], sys.argv[3])
