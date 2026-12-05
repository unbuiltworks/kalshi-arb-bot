#!/usr/bin/env python3
"""Live sports fills, ALL 244 markets with public settlement: subset replay of extension rules
(scripts/l5_btc5m_eval/residual_paths/replay.py via guard_transfer_eval.subset_eval) with
equal-volume and 10 c price-matched random controls. Research only, offline.

Rules: NX = never extend (an imbalance-increasing part is kept only when it starts from a flat
position, i.e. an OPEN/REOPEN; completions shrink to the replayed deficit); G0 = last-fill guard (reference, now unbiased sample).
Splits: ALL, time halves (median first-fill time), era A/B/C.
"""
import bisect, collections, datetime as dt, gzip, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import guard_transfer_eval as GE  # noqa: E402

osdir, settle_json, out = sys.argv[1:4]
fl = json.load(open(os.path.join(osdir, "fills.json")))
st = {k: float(v["settlementPx"]) for k, v in json.load(open(settle_json))["markets"].items()}
by = collections.defaultdict(list)
for f in sorted(fl, key=lambda j: j["t"]):
    by[f["slug"]].append(dict(t=f["t"], side=f["side"], px=float(f["px"]), q=float(f["qty"])))
# touch spread at each fill from the logged quote event series (<= 120 s old), else unknown
EV = {}
for ln in gzip.open(os.path.join(osdir, "events.jsonl.gz"), "rt"):
    d = json.loads(ln)
    q = []
    for e in d["events"]:
        try:
            b, a = float(e["bid"]), float(e["ask"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0 < b < a < 1:
            q.append((dt.datetime.fromisoformat(e["t"]).timestamp(), a - b))
    q.sort()
    EV[d["slug"]] = q
SPREAD = {}
for s_, L in by.items():
    q = EV.get(s_) or []
    T_ = [x[0] for x in q]
    for f in L:
        t = dt.datetime.fromisoformat(f["t"]).timestamp()
        k = bisect.bisect_right(T_, t) - 1
        SPREAD[f["t"]] = q[k][1] if k >= 0 and t - q[k][0] <= 120 else None
first = sorted(L[0]["t"] for L in by.values())
cut = first[len(first) // 2]
W, S, G = {}, {}, {}
for s, L in by.items():
    W[s] = GE.to_replay(L)
    S[s] = st[s]
    era = "A" if L[0]["t"] < "2026-11-17T23:30" else "B" if L[0]["t"] < "2026-11-22T01:00" else "C"
    G[s] = ["ALL", "H1" if L[0]["t"] < cut else "H2", "era " + era]
order = ["ALL", "H1", "H2", "era A", "era B", "era C"]
lines = [f"# Live subset replay, all 244 markets (time split at {cut[:16]}Z), {GE.SEEDS} seeds", ""]
def _flat(st_):
    return abs(st_["inv"]["UP"][0] - st_["inv"]["DOWN"][0]) < 1e-9


# NX: an imbalance-increasing part is kept only when it starts from a flat (balanced) position
def _os(st_, x, unknown_keep, k=3):
    if not _flat(st_):
        return True
    sp = SPREAD.get(x["t"])
    if sp is None:
        return unknown_keep
    return sp >= 0.01 * k - 1e-9


def _os3(st_, x, unknown_keep):
    return _os(st_, x, unknown_keep, 3)


# OS3: an opening (from flat) is kept only if the touch spread at the fill was >= 3 c
# (OS3k keeps openings whose spread is unknown, OS3d drops them)
rules = {"NX": lambda tol: (lambda st_, x: _flat(st_)), "G0": None,
         "OS3k": lambda tol: (lambda st_, x: _os3(st_, x, True)),
         "OS3d": lambda tol: (lambda st_, x: _os3(st_, x, False)),
         "OS2k": lambda tol: (lambda st_, x: _os(st_, x, True, 2))}
orig = GE.rule_for
res = {}
for name, rf in rules.items():
    GE.rule_for = rf if rf else orig
    tab = GE.subset_eval(W, S, G, 0.0, order)
    res[name] = tab
    lines.append(f"## {name}")
    lines.append("")
    lines.append("| split | n | base $ | rule $ | Δ $ | matched base→rule | residual base→rule | contracts base→rule | EQV ctrl Δ (rule beats) | PXM ctrl Δ (rule beats) |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for g in order:
        o = tab[g]
        lines.append(f"| {g} | {o['n']} | {o['base']:+.2f} | {o['guard']:+.2f} | **{o['delta']:+.2f}** | {o['matched'][0]:+.2f}→{o['matched'][1]:+.2f} | "
                     f"{o['resid'][0]:+.2f}→{o['resid'][1]:+.2f} | {o['contracts'][0]:.1f}→{o['contracts'][1]:.1f} | "
                     f"{o['ev_mean']:+.2f} ({100*o['ev_beats']:.0f}%) | {o['pm_mean']:+.2f} ({100*o['pm_beats']:.0f}%) |")
    lines.append("")
GE.rule_for = orig
open(out, "w").write("\n".join(lines) + "\n")
print("\n".join(lines))

# ---- open-matched control for OS3k: random drop of OPENINGS WITH A KNOWN SPREAD (the only fills the
# rule can act on), drop probability set so the dropped opening contracts match the rule per split
import random  # noqa: E402
R = GE.R


def run_split(keys, rule):
    tot = 0.0
    dropped = 0.0
    for k in keys:
        R.DROPS.clear()
        inv, kept, dr, _ = R.run(W[k], rule=rule)
        tot += GE.settle_s(inv, S[k])
        dropped += dr
    return tot, dropped


lines2 = []
for KK in (3, 2):
  lines2 += ["", f"## OS{KK}k vs open-matched random control (random drop of openings with a known spread)", "",
             "| split | rule Δ $ | rule ct dropped | control Δ mean $ | control ct dropped (mean) | rule beats |",
             "|---|---|---|---|---|---|"]
  for g in order:
      keys = [k for k in W if g in G[k]]
      base, _ = run_split(keys, None)
      rv, rd = run_split(keys, lambda st_, x: _os(st_, x, True, KK))
      known = sum(x["q"] for k in keys for x in W[k] if SPREAD.get(x["t"]) is not None)
      lo, hi = 0.0, 1.0
      for _ in range(18):          # calibrate p so the control drops as many contracts as the rule
          p = (lo + hi) / 2
          rng = random.Random(11)
          _, cd = run_split(keys, lambda st_, x: (not _flat(st_)) or SPREAD.get(x["t"]) is None or rng.random() >= p)
          if cd < rd:
              lo = p
          else:
              hi = p
      vals, cds = [], []
      for sd in range(GE.SEEDS if GE.SEEDS < 200 else 200):
          rng = random.Random(1000 + sd)
          v, cd = run_split(keys, lambda st_, x: (not _flat(st_)) or SPREAD.get(x["t"]) is None or rng.random() >= p)
          vals.append(v - base); cds.append(cd)
      beats = sum(1 for v in vals if rv - base > v + 1e-12) / len(vals)
      lines2.append(f"| {g} | {rv-base:+.2f} | {rd:.1f} | {sum(vals)/len(vals):+.2f} | {sum(cds)/len(cds):.1f} | {100*beats:.0f}% |")
open(out, "a").write("\n".join(lines2) + "\n")
print("\n".join(lines2))
