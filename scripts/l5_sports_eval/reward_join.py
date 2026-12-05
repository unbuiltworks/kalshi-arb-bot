#!/usr/bin/env python3
"""Phase 3 (5 Dec 2026): reward ELIGIBILITY JOIN for the PMUS sports lane.

Read-only research. No network, no Railway, no env reads, no src/ change.

Joins, per market and UTC day:
  * programme eligibility from every programme catalogue already in the
    repo / evidence branch (basis recorded per row, never silently imputed):
      OBSERVED      slug listed by a catalogue snapshot or the bot's own
                    `reward_program` log line, or a rows_116 row whose
                    programme the venue confirmed
      PRIOR_INFERRED  rows_116 row whose programme an earlier analysis inferred
      NOT_LISTED_28NOV  slug dated 27-29 Nov, absent from the 28 Nov rewards
                    page although that page lists its family's programmes
                    (evidence of ineligibility, e.g. an untiered CFB game)
      FAMILY_INFERRED  family (slug prefix + league) has a moneyline
                    programme somewhere in the catalogues; slug not observed
      NONE          no programme for the family in any catalogue
  * programme parameters: pool, targetSize, discountFactor, maxSpread
  * OUR resting orders (campaign orders.csv, c02-c14, 22-30 Nov): contract-
    hours by phase, order size, ticks behind best
  * the venue reward rows (rows_116.csv = every bot-era row, 14 Nov-1 Dec,
    PAID $18.06 / SKIPPED $1.55 / PENDING $0.03)

Venue rule (docs, read 2 Dec): Target Size is an AGGREGATE book threshold,
"not a per-person cap"; there is no per-trader minimum size. An order scores
when its side reaches Target Size and the order lies within the walk from
the best price to Target Size; maxSpread (when set) is a test of the BOOK.
So "did our order meet min size" is answered as: no per-trader minimum
exists; at the touch (ticks behind best = 0) an order is always inside the
walk; behind the touch it depends on depth we mostly did not record.

MODELED reward: per-programme $ per resting contract-hour FITTED on the
14-18 Nov rows only (out of sample for 21 Nov onward), times our resting
contract-hours in that period. Labelled MODELED, never money.

Outputs (in --out): catalogue_index.json, market_join.csv,
reward_join_summary.json; prints the reconciliation.
"""
import argparse
import collections
import csv
import datetime as dt
import glob
import gzip
import json
import os

LIVE_LIKE = {"live"}


def fam(slug):
    p = slug.split("-")
    return (p[0], p[1] if len(p) > 1 else "")


def day(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d")


def iso(s):
    s = s.strip().replace("Z", "+00:00")
    if "." in s:
        head, frac = s.split(".", 1)
        tz = ""
        for sep in ("+", "-"):
            if sep in frac:
                frac, tz = frac.split(sep, 1)
                tz = sep + tz
                break
        s = head + "." + frac[:6] + tz
    return dt.datetime.fromisoformat(s).timestamp()


def slug_date(slug):
    for part in [slug[i:i + 10] for i in range(len(slug) - 9)]:
        try:
            dt.date.fromisoformat(part)
            return part
        except ValueError:
            pass
    return None


def prog_key(pid):
    """programme family without the series date: cfb_t1_ml_live_20261125 ->
    cfb_t1_ml_live."""
    p = pid.split("_")
    return "_".join(x for x in p if not (x.isdigit() and len(x) == 8))


def rate_key(pid):
    """key into the 14-18 Nov fitted rates: CFB tiers share the fitted
    cfb_t?_ml_live rate (14 Nov rows predate the tier series)."""
    k = prog_key(pid)
    for t in ("cfb_t1_ml_live", "cfb_t2_ml_live", "cfb_t3_ml_live"):
        if k == t:
            return "cfb_t?_ml_live"
    return k


def norm_period(p):
    p = (p or "").lower()
    return "day_of" if p in ("day_of", "dayof", "pre_game", "pregame") else p


# ----------------------------------------------------------- catalogues
def load_catalogues(repo, sev):
    ent = []      # dict(slug, programId, period, pool, target, df, maxSpread, src)

    def add(slug, pid, period, pool, target, df, ms, src):
        ent.append({"slug": slug, "programId": pid, "period": period,
                    "pool": pool, "target": target, "df": df,
                    "maxSpread": ms, "src": src})

    d = json.load(gzip.open(os.path.join(
        repo, "data/pmus/incentives_2026-11-27/active_programs.json.gz")))
    for p in d["programs"]:
        for tp in p.get("timePeriods") or []:
            add(p["marketSlug"], tp["programId"], tp["period"],
                tp.get("rewardPool"), tp.get("targetSize"),
                tp.get("discountFactor"), tp.get("maxSpread"), "active_27nov")
    d = json.load(gzip.open(os.path.join(
        repo, "analysis/l5/sports/reward_economics_20261127/"
        "slate_books_programmes.json.gz")))
    for m in d["markets"]:
        if m.get("programId"):
            add(m["slug"], m["programId"], m.get("period"), m.get("pool"),
                m.get("target"), m.get("df"), m.get("maxSpread"),
                "slate_27nov")
    page = json.load(open(os.path.join(
        repo, "data/pmus_crypto_rewards_20261129/"
        "rewards_page_programmes_20261128.json")))
    for p in page:
        for s in p.get("symbols") or []:
            add(s["slug"], p["programId"], p.get("period"), p.get("rewardPool"),
                p.get("targetSize"), p.get("discountFactor"),
                p.get("maxSpread"), "page_28nov")
    d = json.load(gzip.open(os.path.join(
        repo, "analysis/l5/sports/reward_campaign_20261202/"
        "eligible_markets.json.gz")))
    for r in d["rows"]:
        for tp in r.get("periods") or []:
            add(r["slug"], tp["programId"], tp.get("period"),
                tp.get("rewardPool"), tp.get("targetSize"),
                tp.get("discountFactor"), tp.get("maxSpread"), "slate_2dec")
    for fn in sorted(glob.glob(os.path.join(sev, "campaigns/*/events.jsonl.gz"))):
        for ln in gzip.open(fn, "rt"):
            if '"reward_program"' not in ln:
                continue
            e = json.loads(ln)
            if e.get("kind") == "reward_program" and e.get("program_id"):
                add(e["slug"], e["program_id"], e.get("period"),
                    e.get("pool"), e.get("targetSize"), None,
                    e.get("maxSpread"), "bot_log")
    page_fams = collections.defaultdict(set)
    for p in page:
        for s in p.get("symbols") or []:
            page_fams[fam(s["slug"])].add(prog_key(p["programId"]))
    return ent, page_fams


# --------------------------------------------------------- reward rows
def load_rows(repo):
    return list(csv.DictReader(open(os.path.join(
        repo, "analysis/l5/sports/reward_grouping_20261202/rows_116.csv"))))


# ------------------------------------------------------- our orders
def load_orders(sev):
    rows = []
    for fn in sorted(glob.glob(os.path.join(sev, "campaigns/*/orders.csv"))):
        camp = os.path.basename(os.path.dirname(fn))[:3]
        for r in csv.DictReader(open(fn)):
            r["camp"] = camp
            rows.append(r)
    by = collections.defaultdict(list)
    for r in rows:
        by[(r["slug"], r["side"])].append(r)
    act = collections.defaultdict(lambda: collections.defaultdict(float))
    meta = collections.defaultdict(lambda: {"n": 0, "qty": [], "ticks": [],
                                            "camps": set(), "days": set(),
                                            "close_known": 0})
    for (slug, side), lst in by.items():
        lst.sort(key=lambda r: r["t"])
        for i, r in enumerate(lst):
            t0 = iso(r["t"])
            if r["close_t"]:
                t1 = iso(r["close_t"])
                meta[slug]["close_known"] += 1
            else:
                # unknown close: until our next order on that side, at most
                # 10 min (the 2 Dec grouping study's approximation)
                nxt = iso(lst[i + 1]["t"]) if i + 1 < len(lst) else t0 + 600
                t1 = min(nxt, t0 + 600)
            t1 = max(t1, t0)
            q = float(r["qty"] or 0)
            ph = r["phase"] or "unknown"
            act[slug][(day(t0), ph)] += q * (t1 - t0) / 3600.0
            m = meta[slug]
            m["n"] += 1
            m["qty"].append(q)
            if r["ticks_behind_best_bid"]:
                m["ticks"].append(float(r["ticks_behind_best_bid"]))
            m["camps"].add(r["camp"])
            m["days"].add(day(t0))
    return act, meta


# ------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--sev", required=True)
    ap.add_argument("--replay", default="reports/evidence/sports_winwin_20261205/"
                    "phase2/floor_policy_markets_as05.jsonl.gz")
    ap.add_argument("--out", required=True)
    A = ap.parse_args()
    os.makedirs(A.out, exist_ok=True)

    ent, page_fams = load_catalogues(A.repo, A.sev)
    rows = load_rows(A.repo)
    act, meta = load_orders(A.sev)
    replay = sorted({json.loads(ln)["slug"] for ln in gzip.open(
        os.path.join(A.repo, A.replay), "rt")})

    by_slug = collections.defaultdict(list)
    for e in ent:
        by_slug[e["slug"]].append(e)
    rows_by = collections.defaultdict(list)
    for r in rows:
        rows_by[r["marketSlug"]].append(r)
    for r in rows:
        if r["programId_basis"] == "confirmed" and r["programId"]:
            by_slug[r["marketSlug"]].append({
                "slug": r["marketSlug"], "programId": r["programId"],
                "period": r["period"], "pool": r["pool_usd"] or None,
                "target": r["target"] or None, "df": r["df"] or None,
                "maxSpread": None, "src": "rows116_confirmed"})
    # family -> moneyline-type programme keys seen anywhere (aec = event
    # winner contracts; astatc = player props)
    fam_prog = collections.defaultdict(set)
    fam_params = collections.defaultdict(dict)
    for e in ent:
        k = prog_key(e["programId"])
        fam_prog[fam(e["slug"])].add(k)
        fam_params[k].setdefault(e["period"], (e["pool"], e["target"], e["df"],
                                               e["maxSpread"]))

    # ---- rate fit: 14-18 Nov rows only ($ / resting contract-hour)
    fit = collections.defaultdict(lambda: [0.0, 0.0])
    for r in rows:
        if r["date_et"] > "2026-11-18" or not r["programId"]:
            continue
        cm = float(r["rest_contract_min_approx"] or 0)
        if cm <= 0:
            continue
        k = (rate_key(r["programId"]), norm_period(r["period"]))
        fit[k][0] += float(r["reward_usd"])
        fit[k][1] += cm / 60.0
    rate = {k: v[0] / v[1] for k, v in fit.items() if v[1] > 0}

    def basis(slug):
        obs = [e for e in by_slug.get(slug, []) if e["src"] != "rows116_confirmed"]
        if obs or any(e["src"] == "rows116_confirmed" for e in by_slug.get(slug, [])):
            return "OBSERVED", sorted({(e["programId"], e["period"]) for e in
                                       by_slug[slug]})
        rr = rows_by.get(slug)
        if rr and rr[0]["programId"]:
            return "PRIOR_INFERRED", sorted({(r["programId"], r["period"])
                                             for r in rr})
        f = fam(slug)
        sd = slug_date(slug) or ""
        if "2026-11-27" <= sd <= "2026-11-29" and page_fams.get(f):
            return "NOT_LISTED_28NOV", sorted(page_fams[f])
        if fam_prog.get(f):
            return "FAMILY_INFERRED", sorted(fam_prog[f])
        return "NONE", []

    # ---- per-market join (bot activity markets + reward-row markets + replay)
    out_rows = []
    slugs = sorted(set(act) | set(rows_by) | set(replay))
    for s in slugs:
        b, progs = basis(s)
        a = act.get(s, {})
        live_ch = sum(v for (d_, ph), v in a.items() if ph == "live")
        pre_ch = sum(v for (d_, ph), v in a.items() if ph == "pregame")
        unk_ch = sum(v for (d_, ph), v in a.items() if ph not in ("live", "pregame"))
        m = meta.get(s)
        rr = rows_by.get(s, [])
        st = collections.Counter()
        for r in rr:
            st[r["status"]] += float(r["reward_usd"])
        # programme params for the periods we rested in
        params = {}
        for e in by_slug.get(s, []):
            params.setdefault(norm_period(e["period"]), (
                e["programId"], e["pool"], e["target"], e["df"], e["maxSpread"]))
        mod = 0.0
        mod_basis = []
        for ph, ch in (("live", live_ch), ("day_of", pre_ch)):
            if ch <= 0:
                continue
            pid = params.get(ph, (None,))[0]
            keys = [(rate_key(pid), ph)] if pid else \
                [(rate_key(k), ph) for k in (fam_prog.get(fam(s)) or [])
                 if norm_period(k.split("_")[-1]) == ph or ph in k]
            if b in ("NONE", "NOT_LISTED_28NOV"):
                keys = []
            rs = [rate[k] for k in keys if k in rate]
            if rs:
                mod += ch * (sum(rs) / len(rs))
                mod_basis.append("%s:%s" % (ph, "|".join(k[0] for k in keys if k in rate)))
            elif keys:
                mod_basis.append("%s:no_fitted_rate" % ph)
        lv = params.get("live")
        out_rows.append({
            "slug": s, "family": "-".join(fam(s)), "slug_date": slug_date(s),
            "in_replay": s in replay, "bot_orders": m["n"] if m else 0,
            "campaigns": ",".join(sorted(m["camps"])) if m else "",
            "order_days": ",".join(sorted(m["days"])) if m else "",
            "mean_qty": round(sum(m["qty"]) / len(m["qty"]), 3) if m and m["qty"] else None,
            "median_ticks_behind": (sorted(m["ticks"])[len(m["ticks"]) // 2]
                                    if m and m["ticks"] else None),
            "share_at_touch": (round(sum(1 for x in m["ticks"] if x == 0) /
                                     len(m["ticks"]), 3) if m and m["ticks"] else None),
            "rest_ch_live": round(live_ch, 3), "rest_ch_pregame": round(pre_ch, 3),
            "rest_ch_unknown_phase": round(unk_ch, 3),
            "eligibility_basis": b,
            "programmes": ";".join("%s/%s" % x if isinstance(x, tuple) else x
                                   for x in progs),
            "live_pool": lv[1] if lv else None, "live_target": lv[2] if lv else None,
            "live_df": lv[3] if lv else None, "live_maxSpread": lv[4] if lv else None,
            "rows116_n": len(rr),
            "paid_usd": round(st["PAID"], 2), "skipped_usd": round(st["SKIPPED"], 2),
            "pending_usd": round(st["PENDING"], 2),
            "row_period_end_day": ",".join(sorted({r["utc_period_end_group"] for r in rr})),
            "rows116_rest_c_min": round(sum(float(r["rest_contract_min_approx"] or 0)
                                            for r in rr), 1),
            "modeled_usd_fit1418": round(mod, 4), "modeled_basis": ";".join(mod_basis),
        })
    keys = list(out_rows[0].keys())
    with open(os.path.join(A.out, "market_join.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(out_rows)
    json.dump({"fam_prog": {"-".join(k): sorted(v) for k, v in fam_prog.items()},
               "programme_params": {k: {p: v for p, v in d.items()}
                                    for k, d in fam_params.items()},
               "rate_fit_14_18nov_usd_per_resting_contract_hour":
                   {"%s|%s" % k: round(v, 5) for k, v in rate.items()},
               "rate_fit_inputs": {"%s|%s" % k: [round(v[0], 2), round(v[1], 2)]
                                   for k, v in fit.items()},
               "sources": collections.Counter(e["src"] for e in ent)},
              open(os.path.join(A.out, "catalogue_index.json"), "w"), indent=1,
              default=str)

    # ---------------------------------------------------- summaries
    S = {}
    # (1) activity markets (22-30 Nov orders) classified
    actm = [r for r in out_rows if r["bot_orders"] > 0]
    cls = collections.defaultdict(lambda: collections.Counter())
    for r in actm:
        elig = r["eligibility_basis"] in ("OBSERVED", "PRIOR_INFERRED", "FAMILY_INFERRED")
        has_row = r["rows116_n"] > 0
        c = ("eligible+row" if elig and has_row else
             "eligible+NO_ROW" if elig else
             "not_eligible+row" if has_row else "not_eligible+no_row")
        cls[c]["markets"] += 1
        cls[c]["live_ch"] += r["rest_ch_live"]
        cls[c]["pre_ch"] += r["rest_ch_pregame"]
        cls[c]["paid"] += r["paid_usd"]
        cls[c]["skipped"] += r["skipped_usd"]
        cls[c]["pending"] += r["pending_usd"]
        cls[c]["modeled"] += r["modeled_usd_fit1418"]
        cls[c]["basis_" + r["eligibility_basis"]] += 1
    nr = collections.defaultdict(lambda: collections.Counter())
    for r in actm:
        elig = r["eligibility_basis"] in ("OBSERVED", "PRIOR_INFERRED",
                                          "FAMILY_INFERRED")
        if elig and r["rows116_n"] == 0:
            f = r["family"]
            nr[f]["markets"] += 1
            nr[f]["live_ch"] += r["rest_ch_live"]
            nr[f]["pre_ch"] += r["rest_ch_pregame"]
            nr[f]["modeled"] += r["modeled_usd_fit1418"]
            if r["modeled_usd_fit1418"] >= 0.005:
                nr[f]["markets_modeled_ge_half_cent"] += 1
                nr[f]["modeled_ge_half_cent_usd"] += r["modeled_usd_fit1418"]
    S["eligible_no_row_by_family"] = {k: {kk: round(vv, 3) for kk, vv in v.items()}
                                      for k, v in sorted(nr.items())}
    S["activity_22_30nov_by_class"] = {k: {kk: round(vv, 3) for kk, vv in v.items()}
                                       for k, v in cls.items()}
    # (2) by family for activity markets
    fm = collections.defaultdict(lambda: collections.Counter())
    for r in actm:
        f = r["family"]
        fm[f]["markets"] += 1
        fm[f]["live_ch"] += r["rest_ch_live"]
        fm[f]["pre_ch"] += r["rest_ch_pregame"]
        fm[f]["computed_rows_usd"] += r["paid_usd"] + r["skipped_usd"] + r["pending_usd"]
        fm[f]["paid"] += r["paid_usd"]
        fm[f]["modeled"] += r["modeled_usd_fit1418"]
        fm[f]["with_row"] += r["rows116_n"] > 0
        fm[f]["elig_" + r["eligibility_basis"]] += 1
        if r["share_at_touch"] is not None:
            fm[f]["at_touch_w"] += r["share_at_touch"]
            fm[f]["at_touch_n"] += 1
    S["activity_22_30nov_by_family"] = {k: {kk: round(vv, 3) for kk, vv in v.items()}
                                        for k, v in sorted(fm.items())}
    # (3) ledger by UTC period-end day, with whether our activity is in data
    led = collections.defaultdict(lambda: collections.Counter())
    for r in rows:
        g = r["utc_period_end_group"] or r["date_et"]
        led[g][r["status"] + "_usd"] += float(r["reward_usd"])
        led[g][r["status"] + "_n"] += 1
        led[g]["rows_with_orders_in_evidence"] += r["marketSlug"] in act
        led[g]["basis_" + (r["programId_basis"].split(" ")[0] or "none")] += 1
    S["ledger_by_utc_period_end_day"] = {k: {kk: round(vv, 2) for kk, vv in v.items()}
                                         for k, v in sorted(led.items())}
    # (4) modeled vs computed for 21 Nov+ rows with activity in evidence
    rec = collections.defaultdict(lambda: collections.Counter())
    for r in actm:
        g = r["row_period_end_day"] or ("no_row:" + (r["order_days"].split(",")[-1]))
        g = g.split(",")[0]
        rec[g]["modeled"] += r["modeled_usd_fit1418"]
        rec[g]["computed"] += r["paid_usd"] + r["skipped_usd"] + r["pending_usd"]
        rec[g]["paid"] += r["paid_usd"]
        rec[g]["markets"] += 1
    S["modeled_vs_computed_by_day_activity_markets"] = {
        k: {kk: round(vv, 3) for kk, vv in v.items()} for k, v in sorted(rec.items())}
    # (5) replay markets eligibility
    rp = collections.defaultdict(lambda: collections.Counter())
    for r in out_rows:
        if r["in_replay"]:
            rp[r["family"]][r["eligibility_basis"]] += 1
    S["replay_markets_eligibility"] = {k: dict(v) for k, v in sorted(rp.items())}
    S["rate_fit_14_18nov"] = {"%s|%s" % k: round(v, 4) for k, v in rate.items()}
    json.dump(S, open(os.path.join(A.out, "reward_join_summary.json"), "w"), indent=1)
    print(json.dumps(S, indent=1))


if __name__ == "__main__":
    main()
