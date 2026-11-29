"""Stage 0 verdict from the keyless harness log (stage0_harness.py). MODELLED observation; nothing placed.
usage: stage0_report.py <run dir> [out.json]"""
import sys, json, collections, statistics as st, time
rows = [json.loads(l) for l in open(sys.argv[1] + "/stage0.jsonl")]
loop_err = [r for r in rows if "loop_err" in r]; rows = [r for r in rows if "slug" in r]
rows.sort(key=lambda r: (r["slug"], r["t"]))
per = collections.defaultdict(list)
for r in rows: per[r["slug"]].append(r)
BASIS = {"shared_program_et_day": 50.0, "per_contract_et_day": 150.0}
out = {"span": [time.strftime("%d %H:%M", time.gmtime(min(r["t"] for r in rows))), time.strftime("%d %H:%M", time.gmtime(max(r["t"] for r in rows)))],
       "hours": round((max(r["t"] for r in rows) - min(r["t"] for r in rows)) / 3600, 2), "markets": {}, "loop_errors": len(loop_err)}
day = collections.defaultdict(lambda: collections.defaultdict(float)); focus_s = collections.Counter(); tot_s = 0.0
focus_seq = []
for slug, xs in per.items():
    obs = qg = qn = 0.0
    for a, b in zip(xs, xs[1:]):
        dtm = b["t"] - a["t"]
        if dtm > 30: continue
        obs += dtm; qg += dtm * bool(a.get("qual_gate")); qn += dtm * bool(a.get("qual_no_gate"))
        is_focus = a.get("focus") == slug
        if is_focus:
            focus_s[slug] += dtm
            day[a["et_day"]]["focus_share_s_gate"] += dtm * (a.get("share") or 0) * bool(a.get("qual_gate"))
            day[a["et_day"]]["focus_share_s_no_gate"] += dtm * (a.get("share") or 0)
        day[a["et_day"]]["%s_share_s_gate" % slug.split("-")[1]] += dtm * (a.get("share") or 0) * bool(a.get("qual_gate"))
        day[a["et_day"]]["%s_share_s_no_gate" % slug.split("-")[1]] += dtm * (a.get("share") or 0)
        day[a["et_day"]]["%s_obs_s" % slug.split("-")[1]] += dtm
    ms = sorted(r["step_ms"] for r in xs)
    out["markets"][slug] = {"rows": len(xs), "observed_h": round(obs / 3600, 2), "qualifying_frac_with_touch_gate": round(qg / obs, 4) if obs else None,
        "qualifying_frac_without_touch_gate": round(qn / obs, 4) if obs else None, "focus_frac": round(focus_s[slug] / obs, 4) if obs else None,
        "step_ms": {"p50": ms[len(ms) // 2], "p99": ms[int(.99 * (len(ms) - 1))], "max": ms[-1]},
        "book_age_le_30s_frac": round(sum(1 for r in xs if r.get("book_age_s") is not None and r["book_age_s"] <= 30) / len(xs), 4),
        "index_age_le_30s_frac": round(sum(1 for r in xs if r.get("index_age_s") is not None and r["index_age_s"] <= 30) / len(xs), 4),
        "step_errors": sum(1 for r in xs if r.get("err")), "metric_errors": sum(1 for r in xs if r.get("metric_err")),
        "blocks": dict(collections.Counter(str(r.get("block")) for r in xs).most_common(6)),
        "why_no_quote": dict(collections.Counter(json.dumps(r.get("why"), sort_keys=True) for r in xs if not r.get("qual_no_gate")).most_common(4)),
        "last_would_quote": next((r["quote"] for r in reversed(xs) if r.get("quote")), None),
        "max_live_orders": max(r.get("live_orders") or 0 for r in xs), "signed_attempts": max(r.get("signed_attempts") or 0 for r in xs)}
for r in sorted(rows, key=lambda r: r["t"]):
    if not focus_seq or focus_seq[-1][1] != r.get("focus"): focus_seq.append((time.strftime("%d %H:%M:%S", time.gmtime(r["t"])), r.get("focus")))
out["focus_changes"] = len(focus_seq) - 1; out["focus_timeline"] = focus_seq[:60]
out["per_et_day"] = {}
for d, v in sorted(day.items()):
    e = {k: round(x, 2) for k, x in v.items()}
    e["focus_reward_usd"] = {g: {b: round(v["focus_share_s_" + g] * pool / 86400.0, 4) for b, pool in BASIS.items()} for g in ("gate", "no_gate")}
    out["per_et_day"][d] = e
allrows = rows
obs_total = sum(m["observed_h"] for m in out["markets"].values())
focus_any = sum(focus_s.values())
span_s = max(1.0, max(r["t"] for r in rows) - min(r["t"] for r in rows))
qual_focus = sum(v["focus_share_s_gate"] > 0 for v in day.values())
ms_all = sorted(r["step_ms"] for r in allrows)
out["verdict"] = {
 "focus_market_qualified_frac_of_span_with_gate": round(sum(b["t"] - a["t"] for xs in per.values() for a, b in zip(xs, xs[1:]) if b["t"] - a["t"] <= 30 and a.get("focus") == a["slug"] and a.get("qual_gate")) / span_s, 4),
 "focus_market_qualified_frac_of_span_without_gate": round(sum(b["t"] - a["t"] for xs in per.values() for a, b in zip(xs, xs[1:]) if b["t"] - a["t"] <= 30 and a.get("focus") == a["slug"] and a.get("qual_no_gate")) / span_s, 4),
 "step_ms_max": ms_all[-1], "step_ms_p99": ms_all[int(.99 * (len(ms_all) - 1))],
 "feed_and_index_fresh_frac": round(sum(1 for r in allrows if (r.get("book_age_s") or 1e9) <= 30 and (r.get("index_age_s") or 1e9) <= 30) / len(allrows), 4),
 "step_errors": sum(m["step_errors"] for m in out["markets"].values()), "signed_attempts": max(m["signed_attempts"] for m in out["markets"].values()),
 "orders_live_ever": max(m["max_live_orders"] for m in out["markets"].values())}
v = out["verdict"]
v["pass"] = {"qualified_ge_25pct": v["focus_market_qualified_frac_of_span_with_gate"] >= 0.25, "step_ms_max_lt_20": v["step_ms_max"] < 20,
             "fresh_ge_99pct": v["feed_and_index_fresh_frac"] >= 0.99, "zero_step_errors": v["step_errors"] == 0,
             "nothing_signed_or_placed": v["signed_attempts"] == 0 and v["orders_live_ever"] == 0}
if len(sys.argv) > 2: json.dump(out, open(sys.argv[2], "w"), indent=1)
print(json.dumps({k: out[k] for k in ("span", "hours", "verdict", "focus_changes", "per_et_day")}, indent=1))
for s, m in out["markets"].items(): print(s[3:], {k: m[k] for k in ("observed_h", "qualifying_frac_with_touch_gate", "qualifying_frac_without_touch_gate", "focus_frac", "step_ms", "blocks", "why_no_quote", "last_would_quote")})
