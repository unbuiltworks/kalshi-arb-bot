"""Selection / accumulation replay of the PMUS_REWARD_ADJ_REDISTRIBUTE
correction (DEVELOPMENT ONLY) on the same logged RN1_SHARE_RANK passes as
counterfactual.py's selection_replay. OFFLINE, read-only, every reward and
EV figure MODELED (calibration 0.43 applied ONCE, in reward_model_usd_h).

    CF_S=<scratch dir> python3 analysis/l5/sports/counterfactual_20261202/redistribute_replay.py

Imports counterfactual.py (its loaders, not its __main__) and runs, per
pass, the real pmus_reward_adjusted functions:

  A  as deployed       apply_floor + rank (reward-only, per-market $1 test)
  B  pooled            pool_floor (account x UTC day, free slots) + rank
  C  pooled + joint    B + joint + rank_joint, trading edge from the same
                       pass's RN1_TF_SELECT (sign only: the first
                       edge_nonneg slugs +E, then edge_unknown None, then
                       negative -E), E = 0.01 / 0.02 / 0.05 per contract (ASSUMED)
  D  C + accrued       C with the day's earlier venue-computed reward rows
                       (rows_116, PAID or SKIPPED, market ended before the
                       pass) as accrued -- a HINDSIGHT upper bound
  U  upper inputs      C/D at calibration 1.0, uptime 1.0

Accumulation: for the ladder campaigns (c13, c14, d01, d02) whether any
held market would have been CONFIDENT (the only state that may deepen the
ladder / raise its budget) on its UTC day under the pooled floor.
"""
import collections, csv, datetime, gzip, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import counterfactual as CF                       # noqa: E402  (loads data)
from src import pmus_reward_adjusted as RWA        # noqa: E402

MAX_MARKETS = 3          # PMUS_TWO_SIDED_MAX_MARKETS default (campaigns ran 2-3)


def tf_passes():
    out = collections.defaultdict(list)
    for d in CF.CAMPS:
        camp = os.path.basename(d)[:3]
        with gzip.open(d + "/events.jsonl.gz", "rt") as fh:
            for l in fh:
                if '"RN1_TF_SELECT"' not in l:
                    continue
                e = json.loads(l)
                out[camp].append((CF.ts(e["t"]), e))
    for v in out.values():
        v.sort(key=lambda x: x[0])
    return out


TF = tf_passes()
ROWS = list(csv.DictReader(open(os.path.join(
    os.getcwd(), "analysis/l5/sports/reward_grouping_20261202/rows_116.csv"))))


def te_of(camp, t, slug, mag):
    best = None
    for tt, e in TF.get(camp, ()):
        if abs(tt - t) <= 2.0:
            best = e
            break
        if tt > t + 2.0:
            break
    if best is None:
        return None, "no_tf_pass"
    first = best.get("first") or []
    if slug not in first:
        return None, "not_in_tf_first"
    i = first.index(slug)
    nn, un = int(best.get("edge_nonneg") or 0), int(best.get("edge_unknown") or 0)
    if i < nn:
        return mag, "nonneg"
    if i < nn + un:
        return None, "unknown"
    return -mag, "negative"


def accrued_at(t, day):
    v = 0.0
    for r in ROWS:
        if r["utc_period_end_group"] != day or not r["market_end"]:
            continue
        if CF.ts(r["market_end"]) < t:
            v += float(r["reward_usd"] or 0)
    return v


def replay(variant, cal=0.43, uptime=None, mag=0.01):
    up = RWA.UPTIME_ASSUMED if uptime is None else uptime
    res = collections.Counter(); te_cls = collections.Counter()
    promoted = collections.Counter(); changed = []
    sel = sorted(CF.SELECTED, key=lambda x: x[1])
    for camp, t, first in CF.SHARE_RANK:
        held = {s for c, tt, s in sel if c == camp and t - 3 * 3600 <= tt <= t}
        day = datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%d")
        rows, scored = {}, []
        for c in first:
            slug = c["slug"]; scored.append((None, None, slug))
            uh = c.get("usd_per_hour"); cap = CF.f(c.get("capital_usd"))
            te, why = te_of(camp, t, slug, mag) if variant in ("C", "D") else (None, "-")
            te_cls[why] += 1
            if uh is None or not cap:
                rows[slug] = {"slug": slug, "status": "no_estimate"}
                continue
            qty = cap / 0.97
            model = float(uh) * up * cal                       # calibration once
            risk = RWA.FILLS_PER_CONTRACT_H_ASSUMED * 2 * qty * RWA.ADVERSE_TICKS_ASSUMED * 0.01
            rows[slug] = {"slug": slug, "status": "ok", "group": "account|" + day,
                          "reward_model_usd_h": model, "projected_usd": model * RWA.HORIZON_H,
                          "risk_usd_h": risk, "capital_usd": cap, "qty": qty, "tick": 0.01,
                          "fills_per_contract_h": RWA.FILLS_PER_CONTRACT_H_ASSUMED,
                          "trade_edge_usd_per_contract": te, "levels": {"YES": [], "NO": []}}
        h = list(held & set(rows))
        acc = {"account|" + day: accrued_at(t, day)} if variant == "D" else None
        if variant == "A":
            RWA.apply_floor(rows, h)
            out = RWA.rank(scored, rows); pro = RWA.promotable
        else:
            RWA.pool_floor(rows, h, slots=max(0, MAX_MARKETS - len(held)), accrued=acc)
            if variant == "B":
                out = RWA.rank(scored, rows); pro = RWA.promotable
            else:
                RWA.joint(rows)
                out = RWA.rank_joint(scored, rows); pro = RWA.promotable_joint
        res["passes"] += 1
        res["rows_ok"] += sum(1 for r in rows.values() if r.get("status") == "ok")
        res["floor_ok"] += sum(1 for r in rows.values() if r.get("floor_ok"))
        res["promotable"] += sum(1 for r in rows.values() if pro(r))
        res["confident"] += sum(1 for r in rows.values() if variant in ("C", "D") and RWA.confident(r))
        for s, r in rows.items():
            if pro(r):
                promoted[s] += 1
        if [x[2] for x in out] != [x[2] for x in scored]:
            res["order_changed"] += 1
            if len(changed) < 8:
                changed.append(dict(camp=camp, t=datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat()[:19],
                                    old=[x[2] for x in scored][:2], new=[x[2] for x in out][:2],
                                    first_row={k: rows[out[0][2]].get(k) for k in (
                                        "reward_payable_usd_h", "joint_usd_h", "trade_usd_h", "pooled_usd",
                                        "group_projected_usd", "trade_edge_usd_per_contract")}))
    return dict(res), dict(te_cls), dict(promoted.most_common(10)), changed


def outcome(promoted):
    """MODELED: for each promoted slug, whether the campaign traded it and
    its settled P&L in the evidence (the selection would have put it first;
    the fills are the historical ones, NOT a counterfactual fill model)."""
    out = {}
    for s in promoted:
        fs = [r for r in CF.F if r["slug"] == s]
        sp = CF.settle.get(s)
        pnl = None if sp is None or not fs else round(sum(
            r["qty"] * ((sp if r["side"] == "YES" else 1 - sp) - r["px"]) for r in fs), 4)
        out[s] = dict(traded_fills=len(fs), settled_pnl_historical=pnl,
                      venue_rows=[(r["utc_period_end_group"], r["status"], r["reward_usd"])
                                  for r in ROWS if r["marketSlug"] == s])
    return out


def accumulation():
    """Ladder campaigns: would any traded market be CONFIDENT under the
    pooled floor? Day total = the venue-computed rows of that UTC day (a
    hindsight UPPER bound on the pooled projection); trading edge as
    logged (RN1_TF_SELECT edge_unknown for c14; none logged otherwise)."""
    day_tot = collections.defaultdict(float)
    for r in ROWS:
        if r["utc_period_end_group"]:
            day_tot[r["utc_period_end_group"]] += float(r["reward_usd"] or 0)
    out = {}
    for camp in CF.LADDER_CAMPS:
        days = sorted({datetime.datetime.fromtimestamp(r["t"], datetime.timezone.utc).strftime("%Y-%m-%d")
                       for r in CF.F if r["camp"] == camp})
        tfs = TF.get(camp, [])
        nn = sum(int(e.get("edge_nonneg") or 0) for _t, e in tfs)
        out[camp] = dict(days=days, day_venue_total_usd={d: round(day_tot.get(d, 0.0), 2) for d in days},
                         floor_reached=any(day_tot.get(d, 0.0) >= 1.0 for d in days),
                         tf_passes=len(tfs), tf_edge_nonneg_slots=nn)
    return out


if __name__ == "__main__":
    R = {}
    for name, kw in (("A_deployed", dict(variant="A")),
                     ("B_pooled", dict(variant="B")),
                     ("C_pooled_joint_E0.01", dict(variant="C", mag=0.01)),
                     ("C_pooled_joint_E0.02", dict(variant="C", mag=0.02)),
                     ("C_pooled_joint_E0.05", dict(variant="C", mag=0.05)),
                     ("D_pooled_joint_accrued_E0.02", dict(variant="D", mag=0.02)),
                     ("D_pooled_joint_accrued_E0.05", dict(variant="D", mag=0.05)),
                     ("U_A_cal1_up1", dict(variant="A", cal=1.0, uptime=1.0)),
                     ("U_B_cal1_up1", dict(variant="B", cal=1.0, uptime=1.0)),
                     ("U_D_cal1_up1_E0.02", dict(variant="D", cal=1.0, uptime=1.0, mag=0.02))):
        res, tec, pro, ch = replay(**kw)
        R[name] = dict(result=res, trade_edge_class=tec, promoted_top=pro, changed_examples=ch,
                       promoted_outcome=outcome(pro))
    R["accumulation_ladder_campaigns"] = accumulation()
    R["label"] = ("MODELED. Reward = logged usd_per_hour x uptime x calibration (0.43, once); "
                  "risk/fills ASSUMED (module defaults); trading edge sign from RN1_TF_SELECT, "
                  "magnitude ASSUMED; D uses hindsight venue rows as accrued. Not realized.")
    p = os.path.join(HERE, "redistribute_result.json")
    json.dump(R, open(p, "w"), indent=1, default=str)
    for k, v in R.items():
        if isinstance(v, dict) and "result" in v:
            print(k, v["result"], "te:", v["trade_edge_class"], "promoted:", v["promoted_top"])
    print(json.dumps(R["accumulation_ladder_campaigns"], indent=1))
