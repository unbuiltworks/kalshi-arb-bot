"""Trend-aware accumulation (PMUS_BEST_BID_ACQ_TREND and its options) and
the averaging-down gate (PMUS_BEST_BID_ACQ_AVGDOWN_EDGE) against the
current favourite-simple ladder profile (2 Dec 2026). OFFLINE, SIMULATED --
same tapes (21 / 28 Nov), queue fill model, caps, $3 stop counting resting
bids and economics columns as favorite_simple_replay.py (which it drives).
Rewards THEORETICAL; no PAID rows exist for these markets.

"minpor" = the configuration seen on the 2 Dec MIN-POR live run: min edge
0, AS 0, intl guard's not-cheap leg off, ladder N=3, offset 1, clip 0.2.
"live" = the owner's 1-2 Dec settings as in favorite_ladder_replay.py
(min edge -1). The replay's fair is the SETTLED intl band (the replay only
admits on a calm intl book), so a fair that moves fast never admits here
in the first place -- the trend gate can only act on slower drifts.

    python3 analysis/l5/sports/throughput/trend_accumulation_replay.py \\
        OUT.json [slots ...]
"""
import collections
import sys

sys.path.insert(0, 'analysis/l5/sports/throughput')
import favorite_simple_replay as F  # noqa: E402

MINPOR = {"bb_min_edge_usd": "0", "bb_as_usd": "0",
          "bb_acq_skip_not_cheap": True}
LIVE = {"bb_min_edge_usd": "-1", "bb_as_usd": "0",
        "bb_acq_skip_not_cheap": True}
TREND = {"bb_acq_trend": True}
AVG = {"bb_acq_avgdown_edge": "0.01", "bb_acq_avgdown_max_age_s": 5}


def lad(base, off=1, **kw):
    p = dict(F.simple("0.2"), bb_acq_ladder=3, bb_acq_offset_ticks=off,
             bb_acq_recentre="move", bb_acq_hyst="0.02")
    p.update(base)
    p.update(kw)
    return p


V = collections.OrderedDict([
    ("Route B", F.BB),
    ("favorite (production)", F.FAV),
    ("favorite (production), single-level model",
     {k: v for k, v in F.FAV.items() if k != "bb_levels"}),
])
for nm, base in (("minpor", MINPOR), ("live", LIVE)):
    V["%s: current profile" % nm] = lad(base)
    V["%s: + avg-down gate R=0.01" % nm] = lad(base, **AVG)
    V["%s: + trend" % nm] = lad(base, **TREND)
    V["%s: + trend, base levels 2" % nm] = lad(
        base, bb_acq_trend_base_levels=2, **TREND)
    V["%s: + trend, edge size 0.02" % nm] = lad(
        base, bb_acq_trend_full_edge="0.02", **TREND)
    V["%s: + trend, selective hedge" % nm] = lad(
        base, bb_acq_trend_hedge=True, **TREND)
    V["%s: + trend, all options" % nm] = lad(
        base, bb_acq_trend_base_levels=2, bb_acq_trend_full_edge="0.02",
        bb_acq_trend_hedge=True, **TREND)
    V["%s: + trend + avg-down gate" % nm] = lad(base, **dict(TREND, **AVG))
V["minpor: + trend, window 60 s / move 0.01"] = lad(
    MINPOR, bb_acq_trend_window_s=60.0, bb_acq_trend_min_span_s=30.0,
    bb_acq_trend_fair_move="0.01", bb_acq_trend_book_move="0.01", **TREND)
F.VARIANTS.clear()
F.VARIANTS.update(V)
_table = F.table


def table(res, slots):
    """F.table plus the paired difference (by market, 90% bootstrap) of
    every minpor / live row against its family's current profile."""
    rows = _table(res, slots)
    mk = collections.defaultdict(dict)
    for r in res:
        if r["slots"] == slots:
            mk[r["var"]].update(r["mk"])
    lines = []
    for v, row in rows.items():
        fam = v.split(":")[0]
        ref = "%s: current profile" % fam
        if ref not in mk or v == ref:
            continue
        keys = sorted(set(mk[v]) | set(mk[ref]))
        diff = [(mk[v].get(k) or {}).get("pnl", 0.0) -
                (mk[ref].get(k) or {}).get("pnl", 0.0) for k in keys]
        ci = F.boot(diff)
        row["diff_vs_current"] = round(sum(diff), 4)
        row["diff_vs_current_ci90"] = ci
        row["max_unpaired_committed"] = row.get("peak_unpaired_committed")
        lines.append("| %s | %+.2f [%+.2f, %+.2f] | %d |" % (
            v, sum(diff), ci[0], ci[1], len(keys)))
    print("\n#### %d slot(s): paired vs the family's current profile "
          "(by market, 90%% bootstrap) -- SIMULATED\n" % slots)
    print("| Row | vs current [90%] | markets compared |")
    print("|---|---|---|")
    print("\n".join(lines))
    return rows


F.table = table

if __name__ == "__main__":
    F.main()
