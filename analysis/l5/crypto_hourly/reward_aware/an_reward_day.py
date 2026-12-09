"""Which clock defines a reward row's date? Compare each recovered sports reward row's date with its market's
game start (public GET) in UTC and in Eastern Time. READ-ONLY."""
import sys, json, time, collections, datetime as dt
from zoneinfo import ZoneInfo
sys.path.insert(0, sys.argv[1]); import lib
ET = ZoneInfo("America/New_York")
rows = {}
for f in sys.argv[3:]:
    d = json.load(open(f)); d = d["rows"] if isinstance(d, dict) else d
    for r in d: rows[(r["marketSlug"], r["date"])] = r
out = []; miss = 0
for (slug, date), r in sorted(rows.items()):
    try:
        m = lib.get("/v1/market/slug/" + slug)["market"]
    except Exception:
        miss += 1; continue
    g = m.get("gameStartTime"); e = m.get("endDate")
    if not g: miss += 1; continue
    t = dt.datetime.fromisoformat(g.replace("Z", "+00:00"))
    out.append({"slug": slug, "row_date": date, "status": r["status"], "reward": r["reward"], "start_utc": g, "utc_date": t.date().isoformat(),
                "et_date": t.astimezone(ET).date().isoformat(), "utc_hour": t.hour + t.minute / 60, "end": e})
    time.sleep(0.12)
json.dump(out, open(sys.argv[2], "w"), indent=0)
n = len(out); print("rows with a start time", n, "missing", miss)
c = collections.Counter()
for o in out:
    d = dt.date.fromisoformat
    c[("row-ET", (d(o["row_date"]) - d(o["et_date"])).days)] += 1; c[("row-UTC", (d(o["row_date"]) - d(o["utc_date"])).days)] += 1
print(sorted(c.items()))
split = [o for o in out if o["utc_date"] != o["et_date"]]
print("games starting 00:00-05:00Z (UTC date != ET date):", len(split), collections.Counter(("ET" if o["row_date"] == o["et_date"] else "UTC" if o["row_date"] == o["utc_date"] else "other") for o in split))
late = [o for o in out if o["utc_date"] == o["et_date"]]
print("others:", len(late), collections.Counter(("same" if o["row_date"] == o["et_date"] else "prev" if o["row_date"] < o["et_date"] else "next") for o in late))
for o in sorted(split, key=lambda o: o["utc_hour"])[:12]: print("  ", o["slug"][:44], o["start_utc"], "row", o["row_date"], o["status"], o["reward"])
# multiple rows for one market on different dates?
m = collections.defaultdict(list)
for o in out: m[o["slug"]].append(o["row_date"])
print("markets with rows on 2+ dates:", sum(1 for v in m.values() if len(set(v)) > 1), [(k[:40], sorted(set(v))) for k, v in m.items() if len(set(v)) > 1][:6])
