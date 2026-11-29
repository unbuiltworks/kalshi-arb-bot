"""Mapping coverage of the strict soccer resolver over saved copies of both
venues' public slates (read-only; see pmus_soccer_alias_build.py --fetch for
how they are read). Per match: all three legs mapped, or the ONE reason it
is not, in this order of precedence:
  us_market_refused        a US leg fails settlement / leg / orientation
  league_not_in_table      no match of this US league was ever paired
  not_listed_internationally  no international event at the translated slug
                           and none at this kick-off with matching names
  rescheduled_fixture      the international event for these teams at this
                           kick-off carries another (the original) date in
                           its slug: refused on purpose, its no-start rule
                           counts from the original date
  code_unknown             an international event with these two teams
                           exists at this kick-off but the code tables do
                           not lead to it (table needs a rebuild)
  kickoff_mismatch | name_mismatch | orientation | other:<reason>
usage: python3 scripts/pmus_soccer_coverage.py --us US.json --intl INTL.json
       [--out OUT.json]"""
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pmus_soccer_alias_build as AB  # noqa: E402
from src import pmus_soccer_integration as SI  # noqa: E402


def coverage(us, intl_events):
    intl = {e["slug"]: e for e in intl_events}
    im = AB.intl_matches(intl_events)

    def gamma(path):
        s = path.split("slug=")[1]
        return [intl[s]] if s in intl else []
    allow = set(SI.LEAGUE_CODES)
    by = defaultdict(Counter)
    tot = Counter()
    toks, legs, detail = set(), 0, []
    for e in us:
        ms = [m for m in e.get("markets") or []
              if m.get("sportsMarketType") == SI.US_TYPE]
        if not ms:
            continue
        lg = e["slug"].split("-")[0]
        ev, why = SI.event_legs(ms)
        if ev is None:
            cat = "us_market_refused"
            det = why
        else:
            res = [SI.resolve_three_way_strict(gamma, m["slug"], m,
                                               leagues=allow) for m in ms]
            if all(t for t, _w in res):
                cat, det = "mapped", "ok"
                legs += 3
                toks.update(t for t, _w in res)
            else:
                whys = [w for t, w in res if t is None]
                w = whys[0]
                det = w
                if w in ("league_not_allowlisted", "league_not_verified",
                         "intl_event_missing"):
                    near = [i for i in im
                            if abs(i["start"] - ev["start"]) <=
                            SI.START_TOL_S and
                            SI.pair_teams(list(ev["teams"]), i["teams"])]
                    date = e["slug"][-10:]
                    if near and all(i["slug"][-10:] != date for i in near):
                        cat = "rescheduled_fixture"
                    elif near:
                        cat = "code_unknown"
                    elif lg not in SI.LEAGUE_CODES:
                        cat = "league_not_in_table"
                    else:
                        cat = "not_listed_internationally"
                elif w == "start_time_mismatch":
                    cat = "kickoff_mismatch"
                elif w in ("team_name_mismatch",
                           "draw_teams_not_in_us_question",
                           "intl_question_not_this_team"):
                    cat = "name_mismatch"
                elif w.startswith("reversed_outcomes"):
                    cat = "orientation"
                else:
                    cat = "other:" + w
        by[lg]["matches"] += 1
        by[lg][cat] += 1
        tot["matches"] += 1
        tot[cat] += 1
        if cat != "mapped":
            detail.append({"match": e["slug"], "cause": cat, "why": det})
    return {"totals": dict(tot), "legs_mapped": legs,
            "distinct_tokens": len(toks),
            "by_league": {k: dict(v) for k, v in sorted(by.items())},
            "unmapped": detail}


def main(argv):
    opt = {argv[i]: argv[i + 1] for i in range(len(argv) - 1)
           if argv[i] in ("--us", "--intl", "--out")}
    r = coverage(json.load(open(opt["--us"])),
                 json.load(open(opt["--intl"])))
    if "--out" in opt:
        json.dump(r, open(opt["--out"], "w"), indent=1, sort_keys=True)
    print(json.dumps({k: r[k] for k in ("totals", "legs_mapped",
                                         "distinct_tokens")}))
    return r


if __name__ == "__main__":
    main(sys.argv[1:])
