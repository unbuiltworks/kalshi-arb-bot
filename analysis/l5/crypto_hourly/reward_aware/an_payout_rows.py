"""What separates PAID from SKIPPED in the account's recovered sports reward rows? Tests candidate $1.00-floor
scopes against the rows. Rows carry no programme id; 'family' is inferred from the slug. READ-ONLY."""
import sys, json, collections
rows = {}
for f in sys.argv[2:]:
    d = json.load(open(f)); d = d["rows"] if isinstance(d, dict) else d
    for r in d: rows[(r["marketSlug"], r["date"])] = r
rows = [r for r in rows.values() if r["status"] in ("PAID", "SKIPPED")]
FAM = {"tennis": ("atp", "atpcq", "atpdb", "wta", "wtadb", "itfme", "itfwo", "utr"), "esports": ("cs2", "dota2", "lol", "valorant"),
       "table_tennis": ("setkameua", "setkamemd", "setkamecz", "wtt")}
def fam(slug):
    c = slug.split("-")[1]
    for k, v in FAM.items():
        if c in v: return k
    return "team:" + c
def kind(slug): return slug.split("-")[0]          # aec moneyline, asc spread, tsc total
tot = lambda key: collections.Counter()
by = {"row": {}, "account_day": collections.Counter(), "family_day": collections.Counter(), "competition_day": collections.Counter(),
      "market_type_day": collections.Counter()}
for r in rows:
    a = float(r["reward"]); s = r["marketSlug"]; d = r["date"]
    by["account_day"][d] += a; by["family_day"][(d, fam(s))] += a; by["competition_day"][(d, s.split("-")[1])] += a
    by["market_type_day"][(d, kind(s))] += a
def group(r, scope):
    s = r["marketSlug"]; d = r["date"]
    return {"row": float(r["reward"]), "account_day": by["account_day"][d], "family_day": by["family_day"][(d, fam(s))],
            "competition_day": by["competition_day"][(d, s.split("-")[1])], "market_type_day": by["market_type_day"][(d, kind(s))]}[scope]
out = {"rows": len(rows), "paid": sum(1 for r in rows if r["status"] == "PAID"), "scopes": {}}
for scope in ("row", "competition_day", "family_day", "market_type_day", "account_day"):
    best = None
    for thr in (0.5, 0.75, 0.85, 0.9, 1.0):
        ok = sum(1 for r in rows if (group(r, scope) >= thr) == (r["status"] == "PAID"))
        usd_ok = sum(float(r["reward"]) for r in rows if (group(r, scope) >= thr) == (r["status"] == "PAID"))
        res = {"threshold": thr, "rows_right": ok, "rows_wrong": len(rows) - ok, "usd_right_frac": round(usd_ok / sum(float(r["reward"]) for r in rows), 3)}
        if thr == 1.0: out["scopes"][scope] = {"at_1.00": res}
        if best is None or ok > best["rows_right"]: best = res
    out["scopes"][scope]["best_threshold"] = best
days = collections.defaultdict(lambda: collections.defaultdict(lambda: collections.defaultdict(float)))
for r in rows: days[r["date"]][fam(r["marketSlug"])][r["status"]] += float(r["reward"])
out["by_date_family"] = {d: {"account_total": round(by["account_day"][d], 2), **{f: {k: round(x, 2) for k, x in v.items()} for f, v in fs.items()}} for d, fs in sorted(days.items())}
out["skipped_rows_carry_amounts"] = all(float(r["reward"]) > 0 for r in rows if r["status"] == "SKIPPED")
out["skipped_amounts"] = sorted({float(r["reward"]) for r in rows if r["status"] == "SKIPPED"})
json.dump(out, open(sys.argv[1], "w"), indent=1)
for k, v in out["scopes"].items(): print(k.ljust(18), v)
for d, v in out["by_date_family"].items(): print(d, v)
print("skipped rows carry amounts:", out["skipped_rows_carry_amounts"], out["skipped_amounts"])
