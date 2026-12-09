"""Two-sided college name matching for the intl guard (issue #251).

LIVE 2026-12-01 19:37Z: PIN_NOT_CANDIDATE no_international_price_yet for
aec-cbb-ncg-vamil-2026-12-01. PMUS labels CBB outcomes by nickname
(["Spartans","Keydets"]) and intl by "School Nickname" (["UNCG Spartans",
"VMI Keydets"]), so no intl price was ever resolved for college games.

Fixtures are REAL values fetched read-only 2026-12-01 ~23:16Z, trimmed to
the fields the matcher reads:
  PMUS  GET gateway.polymarket.us/v1/market/slug/<slug>  -> {"market": ...}
  intl  GET gamma-api.polymarket.com/markets?slug=<slug minus 'aec-'>
"""
import copy
import json

import pytest

from src import pmus_sports_xv as X


def _side(long, desc, name, safe, alias, abbr, disp):
    return {"long": long, "description": desc,
            "team": {"name": name, "safeName": safe, "alias": alias,
                     "abbreviation": abbr, "displayAbbreviation": disp}}


def _pm(slug, yes, no):
    return {"market": {
        "slug": "aec-" + slug, "closed": False, "marketType": "moneyline",
        "outcomes": json.dumps([yes[0], no[0]], separators=(",", ":")),
        "marketSides": [_side(True, *yes), _side(False, *no)]}}


def _intl(slug, outcomes, toks, question):
    return {"slug": slug, "outcomes": json.dumps(outcomes),
            "clobTokenIds": json.dumps(toks), "closed": False,
            "sportsMarketType": "moneyline", "question": question}


NCG = "cbb-ncg-vamil-2026-12-01"
BC = "cbb-boscol-ga-2026-12-01"
NOVA = "cbb-vill-templ-2026-12-01"
NBA = "nba-ind-cle-2026-12-01"

FIX = {
    NCG: (_pm(NCG, ("Spartans", "UNC Greensboro", "UNC Greensboro",
                    "Spartans", "ncg", "UNCG"),
              ("Keydets", "VMI", "VMI", "Keydets", "vamil", "VMI")),
          _intl(NCG, ["UNCG Spartans", "VMI Keydets"],
                ["2256976254459498018366231747209363742494926508075500701985"
                 "5701587301685046837",
                 "4358892134797617396964352041005715563585539562847312292852"
                 "565933124585960643"],
                "UNCG Spartans vs. VMI Keydets")),
    BC: (_pm(BC, ("Eagles", "Boston College", "Boston College", "Eagles",
                  "boscol", "BC"),
             ("Bulldogs", "Georgia", "Georgia", "Bulldogs", "ga", "UGA")),
         _intl(BC, ["Boston College Eagles", "Georgia Bulldogs"],
               ["3179541480052147373245880574819440248437818045718464977920"
                "0127606681660359742",
                "8481424208783188227020891636547430364502378789843464044621"
                "3231857996494761827"],
               "Boston College Eagles vs. Georgia Bulldogs")),
    NOVA: (_pm(NOVA, ("Wildcats", "Villanova", "Villanova", "Wildcats",
                      "vill", "NOVA"),
               ("Owls", "Temple", "Temple", "Owls", "templ", "TEM")),
           _intl(NOVA, ["Villanova Wildcats", "Temple Owls"],
                 ["941716677313000971443489498036226410149106303278298657360"
                  "76380247842726274716",
                  "109522110131899561802197963283176091634844287631090034560"
                  "621832503813705857869"],
                 "Villanova Wildcats vs. Temple Owls")),
    NBA: (_pm(NBA, ("Pacers", "Indiana Pacers", "Pacers", "Indiana Pacers",
                    "ind", "IND"),
              ("Cavaliers", "Cleveland Cavaliers", "Cavaliers",
               "Cleveland Cavaliers", "cle", "CLE")),
          _intl(NBA, ["Pacers", "Cavaliers"],
                ["818879729394599931890137395046370383149954252284525484283"
                 "29304235556097901656",
                 "214723246809966871066359496341237019106608708628493020246"
                 "58715047879733772245"],
                "Pacers vs. Cavaliers")),
}


def _gamma(rows, calls=None):
    def g(path):
        if calls is not None:
            calls.append(path)
        if path.startswith("/markets?slug="):
            want = path.split("=", 1)[1]
            return [r for r in rows if r.get("slug") == want] \
                if isinstance(rows, list) else rows(want)
        return []
    return g


def _case(slug):
    pm, intl = copy.deepcopy(FIX[slug])
    return pm, intl, json.loads(intl["clobTokenIds"])


def _guard_resolve(pm, gamma):
    """The production guard path: IntlGuard._resolve_one."""
    g = X.IntlGuard(lambda path: pm, gamma, require=True)
    slug = pm["market"]["slug"]
    g._resolve_one(slug)
    return g.token(slug)


@pytest.mark.parametrize("slug", [NCG, BC, NOVA])
def test_college_match_yes_is_the_long_side(slug):
    pm, intl, toks = _case(slug)
    assert _guard_resolve(pm, _gamma([intl])) == toks[0]
    assert X.resolve_market(_gamma([intl]), "aec-" + slug,
                            pm["market"]) == toks[0]
    # the old rules alone still refuse (that was the live bug)
    m = pm["market"]
    assert X.resolve_token(_gamma([intl]), "aec-" + slug,
                           json.loads(m["outcomes"]), X.yes_names(m)) is None


def test_nba_exact_match_unchanged_and_not_refetched():
    pm, intl, toks = _case(NBA)
    calls = []
    assert _guard_resolve(pm, _gamma([intl], calls)) == toks[0]
    assert calls == ["/markets?slug=" + NBA]      # one lookup, as before
    # the two-sided check agrees on its own
    assert X.resolve_two_sided(_gamma([intl]), "aec-" + NBA,
                               pm["market"]) == toks[0]


@pytest.mark.parametrize("slug", [NCG, BC, NOVA, NBA])
def test_reversed_intl_outcome_order_refused(slug):
    pm, intl, toks = _case(slug)
    intl["outcomes"] = json.dumps(list(reversed(json.loads(
        intl["outcomes"]))))
    intl["clobTokenIds"] = json.dumps(list(reversed(toks)))
    assert _guard_resolve(pm, _gamma([intl])) is None


def test_reversed_pmus_orientation_refused():
    """PMUS long side not labelled outcome[0]: orientation unknown."""
    pm, intl, _ = _case(NCG)
    sd = pm["market"]["marketSides"]
    sd[0]["long"], sd[1]["long"] = False, True
    assert _guard_resolve(pm, _gamma([intl])) is None


def test_shared_nickname_on_both_intl_outcomes_refused():
    pm, intl, _ = _case(BC)
    intl["outcomes"] = json.dumps(["Boston College Eagles",
                                   "Georgia Eagles"])
    assert _guard_resolve(pm, _gamma([intl])) is None


def test_nickname_shared_by_both_pmus_teams_refused():
    """Boston College Eagles vs Eastern Michigan Eagles: refuse, even
    though the school words would tell them apart."""
    pm, intl, _ = _case(BC)
    no = pm["market"]["marketSides"][1]
    no["description"] = "Eagles"
    no["team"].update(name="Eastern Michigan", safeName="Eastern Michigan",
                      alias="Eagles", abbreviation="emich",
                      displayAbbreviation="EMU")
    pm["market"]["outcomes"] = '["Eagles","Eagles"]'
    intl["outcomes"] = json.dumps(["Boston College Eagles",
                                   "Eastern Michigan Eagles"])
    assert _guard_resolve(pm, _gamma([intl])) is None
    # distinct labels, but the alias "Eagles" is still shared
    no["description"] = "Eastern Michigan Eagles"
    pm["market"]["outcomes"] = '["Eagles","Eastern Michigan Eagles"]'
    assert _guard_resolve(pm, _gamma([intl])) is None
    # the two-sided check refuses it even when intl names the schools only
    # (no shared suffix). The guard as a whole still accepts that shape
    # through the pre-existing YES-alias rule (intl "Boston College" is
    # the YES team's own name), which this change leaves untouched.
    intl["outcomes"] = json.dumps(["Boston College", "Eastern Michigan"])
    assert X.resolve_two_sided(_gamma([intl]), "aec-" + BC,
                               pm["market"]) is None


def test_both_intl_outcomes_ending_with_one_nickname_refused():
    """Boston College Eagles vs Marquette Golden Eagles: the nicknames
    differ, but both intl outcomes end in "Eagles" -- refused (fail closed
    rather than trust the school words alone)."""
    pm, intl, _ = _case(BC)
    no = pm["market"]["marketSides"][1]
    no["description"] = "Golden Eagles"
    no["team"].update(name="Marquette", safeName="Marquette",
                      alias="Golden Eagles", abbreviation="marq",
                      displayAbbreviation="MARQ")
    pm["market"]["outcomes"] = '["Eagles","Golden Eagles"]'
    intl["outcomes"] = json.dumps(["Boston College Eagles",
                                   "Marquette Golden Eagles"])
    assert _guard_resolve(pm, _gamma([intl])) is None


@pytest.mark.parametrize("other", ["Temple Owls", "Kentucky Wildcats",
                                   "Penn State Nittany Lions", "Owls"])
def test_one_side_matching_only_refused(other):
    pm, intl, _ = _case(NOVA)
    intl["outcomes"] = json.dumps(["Villanova Wildcats", "Drexel Dragons"])
    assert _guard_resolve(pm, _gamma([intl])) is None
    intl["outcomes"] = json.dumps(["Arizona Wildcats", other])
    assert _guard_resolve(pm, _gamma([intl])) is None


def test_intl_outcome_naming_both_teams_refused():
    pm, intl, _ = _case(NOVA)
    intl["outcomes"] = json.dumps(["Villanova Temple Wildcats",
                                   "Temple Owls"])
    assert _guard_resolve(pm, _gamma([intl])) is None


def test_wrong_date_refused():
    pm, intl, _ = _case(NCG)
    intl["slug"] = "cbb-ncg-vamil-2026-12-02"
    # the lookup is by the PMUS date; a row for another date never matches
    assert _guard_resolve(pm, _gamma([intl])) is None
    assert _guard_resolve(pm, _gamma(lambda want: [intl])) is None


def test_duplicate_intl_rows_refused():
    pm, intl, _ = _case(NCG)
    assert _guard_resolve(pm, _gamma(lambda want: [intl, intl])) is None


@pytest.mark.parametrize("venue", ["intl", "pmus"])
def test_closed_refused(venue):
    pm, intl, _ = _case(NCG)
    if venue == "intl":
        intl["closed"] = True
    else:
        pm["market"]["closed"] = True
    assert _guard_resolve(pm, _gamma([intl])) is None


def test_non_moneyline_intl_row_refused():
    pm, intl, _ = _case(NCG)
    intl["sportsMarketType"] = "spreads"
    assert _guard_resolve(pm, _gamma([intl])) is None


def test_paper_path_uses_the_same_matcher():
    pm, intl, toks = _case(NCG)
    p = X.XvPaper(lambda: [{"slug": "aec-" + NCG}], lambda path: pm,
                  _gamma([intl]), lambda *a, **k: None)
    p.refresh()
    assert p.tokens == {"aec-" + NCG: toks[0]}
