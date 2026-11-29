"""Build the verified soccer league / team code tables from the LIVE slates
of both venues (read-only public GETs, or saved copies of them).

A US match and an international match are paired only when
  * the US event's three full-time-winner markets are exactly one home, one
    draw and one away leg with a verified regulation-time settlement basis
    (pmus_soccer_integration.event_legs);
  * the international event has exactly three open moneyline legs
    (home / draw / away), each stating the same regulation-time basis;
  * kick-off times agree within START_TOL_S;
  * both team names pair one-to-one (whole-word matcher, accents folded);
  * exactly ONE international event satisfies all of that.
From the pairs: US league code -> international league code, and per league
US team code -> international team code where they differ. A code that
maps two ways is dropped and listed as a conflict.

usage:
  python3 scripts/pmus_soccer_alias_build.py --us US_EVENTS.json
      --intl INTL_EVENTS.json [--out PROVENANCE.json] [--write-module]
  (--fetch START END instead of --us/--intl reads the public catalogues:
   gateway.polymarket.us /v1/events and gamma-api.polymarket.com /events)
"""
import json
import re
import sys
import time
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import pmus_soccer_integration as SI  # noqa: E402

UA = {"User-Agent": "research-client", "Accept-Encoding": "identity"}
_EV = re.compile(r"^([a-z0-9]+)-([a-z0-9]+)-([a-z0-9]+)-"
                 r"(\d{4}-\d{2}-\d{2})$")
SOCCER_TAG = "100350"


def _get(url, gz=False):
    import gzip
    h = dict(UA)
    if gz:
        h["Accept-Encoding"] = "gzip"
    err = None
    for _ in range(3):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return json.loads(raw)
        except Exception as exc:                         # noqa: BLE001
            err = exc
            time.sleep(2)
    raise err


def fetch(lo, hi):
    us, off = {}, 0
    while off <= 8000:
        d = _get("https://gateway.polymarket.us/v1/events?active=true"
                 "&closed=false&categories=sports&limit=200&offset=%d"
                 "&startDateMin=%s&startDateMax=%s" % (off, lo, hi))
        ev = d.get("events") or []
        for e in ev:
            us[e.get("slug")] = e
        off += 200
        if len(ev) < 200:
            break
    intl, off = {}, 0
    while off <= 2000:
        d = _get("https://gamma-api.polymarket.com/events?closed=false"
                 "&tag_id=%s&limit=100&offset=%d&end_date_min=%s"
                 "&end_date_max=%s" % (SOCCER_TAG, off, lo, hi), gz=True)
        if not isinstance(d, list):
            break
        for e in d:
            intl[e.get("slug")] = e
        off += 100
        if len(d) < 100:
            break
    return list(us.values()), list(intl.values())


def intl_matches(events):
    out = []
    for e in events:
        m = _EV.match(str(e.get("slug") or ""))
        if not m or e.get("closed"):
            continue
        ml = [x for x in e.get("markets") or []
              if x.get("sportsMarketType") == SI.INTL_TYPE]
        lg, h, a, _d = m.groups()
        want = {"%s-%s" % (e["slug"], x) for x in (h, "draw", a)}
        if len(ml) != 3 or {x.get("slug") for x in ml} != want:
            continue
        if not all(SI.intl_settlement_ok(x)[0] and not x.get("closed")
                   for x in ml):
            continue
        teams = [t.strip() for t in str(e.get("title") or "").replace(
            " vs. ", " vs ").split(" vs ")]
        starts = {SI._ts(x.get("gameStartTime")) for x in ml}
        if len(teams) != 2 or None in starts or len(starts) != 1:
            continue
        out.append({"slug": e["slug"], "league": lg, "home": h, "away": a,
                    "teams": teams, "start": starts.pop()})
    return out


def us_matches(events):
    out, refused = [], Counter()
    for e in events:
        ms = [m for m in e.get("markets") or []
              if str(m.get("sportsMarketType") or "") == SI.US_TYPE]
        if not ms:
            continue
        legs, why = SI.event_legs(ms)
        if legs is None:
            refused[why] += 1
            continue
        p = SI.parse_slug(legs["home"])
        out.append({"slug": legs["match"], "league": p["league"],
                    "home": p["home"], "away": p["away"],
                    "teams": list(legs["teams"]), "start": legs["start"]})
    return out, refused


def build(us_events, intl_events):
    U, refused = us_matches(us_events)
    I = intl_matches(intl_events)
    by_t = defaultdict(list)
    for i in I:
        by_t[int(i["start"] // 60)].append(i)
    tol = SI.START_TOL_S
    pairs, unpaired = [], []
    for u in U:
        b = int(u["start"] // 60)
        span = int(tol // 60) + 1
        cands = [i for k in range(b - span, b + span + 1) for i in by_t[k]
                 if abs(i["start"] - u["start"]) <= tol]
        hits = [i for i in cands if SI.pair_teams(u["teams"], i["teams"])
                == "same"]
        if len(hits) == 1:
            pairs.append((u, hits[0]))
        else:
            unpaired.append({"us": u["slug"], "teams": u["teams"],
                             "candidates_at_kickoff": len(cands),
                             "name_hits": [h["slug"] for h in hits]})
    lg_map = defaultdict(Counter)
    for u, i in pairs:
        lg_map[u["league"]][i["league"]] += 1
    leagues, conflicts = {}, []
    for lg, c in sorted(lg_map.items()):
        if len(c) == 1:
            leagues[lg] = next(iter(c))
        else:
            conflicts.append({"league": lg, "maps": dict(c)})
    codes = defaultdict(lambda: defaultdict(Counter))
    names = defaultdict(dict)
    for u, i in pairs:
        if u["league"] not in leagues:
            continue
        for k, n in (("home", 0), ("away", 1)):
            codes[u["league"]][u[k]][i[k]] += 1
            names[u["league"]][u[k]] = [u["teams"][n], i["teams"][n]]
    team_codes = {}
    for lg, cm in sorted(codes.items()):
        for uc, c in sorted(cm.items()):
            if len(c) != 1:
                conflicts.append({"league": lg, "team": uc, "maps": dict(c)})
                continue
            ic = next(iter(c))
            if ic != uc:
                team_codes.setdefault(lg, {})[uc] = ic
    prov = {
        "label": "built from the live public slates of both venues; every "
                 "pair = same kick-off, both team names matched one-to-one, "
                 "three regulation-time legs on each venue",
        "us_matches_with_three_verified_legs": len(U),
        "us_events_refused": dict(refused),
        "intl_matches_with_three_legs": len(I),
        "paired": len(pairs), "unpaired": unpaired, "conflicts": conflicts,
        "leagues": {lg: {"intl": il, "matches": sum(lg_map[lg].values()),
                         "same_code": lg == il}
                    for lg, il in leagues.items()},
        "team_codes": team_codes,
        "team_names": {lg: {uc: {"us": v[0], "intl": v[1],
                                 "intl_code": (team_codes.get(lg) or {}
                                               ).get(uc, uc)}
                            for uc, v in sorted(d.items())}
                       for lg, d in sorted(names.items())},
        "pairs": [{"us": u["slug"], "intl": i["slug"]} for u, i in pairs],
    }
    return leagues, team_codes, prov


def write_module(leagues, team_codes):
    p = Path(__file__).resolve().parents[1] / "src" / \
        "pmus_soccer_integration.py"
    src = p.read_text()

    def block(tag, body):
        nonlocal src
        a = "    # BEGIN GENERATED %s\n" % tag
        b = "    # END GENERATED %s\n" % tag
        i, j = src.index(a) + len(a), src.index(b)
        src = src[:i] + body + src[j:]
    lines, row = [], "   "
    for lg, il in sorted(leagues.items()):
        item = ' "%s": "%s",' % (lg, il)
        if len(row) + len(item) > 78:
            lines.append(row)
            row = "   "
        row += item
    lines.append(row)
    block("LEAGUE_CODES", "\n".join(lines) + "\n")
    lines = []
    for lg, d in sorted(team_codes.items()):
        lines.append('    "%s": {' % lg)
        row = "       "
        for uc, ic in sorted(d.items()):
            item = ' "%s": "%s",' % (uc, ic)
            if len(row) + len(item) > 78:
                lines.append(row)
                row = "       "
            row += item
        lines.append(row)
        lines.append("    },")
    block("TEAM_CODES", "\n".join(lines) + "\n")
    p.write_text(src)


def main(argv):
    opt = {argv[i]: argv[i + 1] for i in range(len(argv) - 1)
           if argv[i] in ("--us", "--intl", "--out")}
    if "--fetch" in argv:
        k = argv.index("--fetch")
        us, intl = fetch(argv[k + 1], argv[k + 2])
    else:
        us = json.load(open(opt["--us"]))
        intl = json.load(open(opt["--intl"]))
    leagues, team_codes, prov = build(us, intl)
    if "--out" in opt:
        Path(opt["--out"]).parent.mkdir(parents=True, exist_ok=True)
        json.dump(prov, open(opt["--out"], "w"), indent=1, sort_keys=True,
                  ensure_ascii=False)
    if "--write-module" in argv:
        write_module(leagues, team_codes)
    print(json.dumps({k: prov[k] for k in (
        "us_matches_with_three_verified_legs", "us_events_refused",
        "intl_matches_with_three_legs", "paired", "conflicts")},
        indent=1))
    print("leagues", len(leagues), "team code entries",
          sum(len(v) for v in team_codes.values()),
          "unpaired", len(prov["unpaired"]))


if __name__ == "__main__":
    main(sys.argv[1:])
