#!/usr/bin/env python3
"""Phase 3 (5 Dec 2026): REWARD-AWARE MAKER ACCUMULATION replay.

Research only: no network, no Railway, no env reads, no src/ change.

What is replayed (one market at a time, the 218 settled tape markets of
phases 1-2, conservative trade-through maker fills, 1 s place / 5 s cancel
latency, a cancel-pending order can still fill -- the floor_policy_sim
machinery):

  every 15 s, per side, ONE maker BUY at the touch (YES bid at the best bid,
  NO bid at 1 - best ask), resting only while the fill price is economically
  attractive: e = fair - px - AS_admit >= 0 (maker fee 0; fair = fresh intl
  mid else PMUS mid; AS_admit = 0.005, the operating case). No hedge rule, no
  forced pairing, no taker. Reward is NOT used in admission (CLAUDE.md:
  rewards never make an otherwise bad trade acceptable).
  Size per side:   R1  Q = 1 contract (current clip)
                   R2  Q = 2
                   RC  Q = the most the existing caps allow ($12 per market
                       spend incl. resting, $1 one-sided imbalance x price
                       incl. resting); caps are NOT raised
  Floor variants (BTC5m lock-and-grow ported, exact 2-vertex form: each
  outcome is worst when every order of the OTHER side fills, so per side
  sum(q*px of fillable orders on s) <= O_other - floor):
                   +LG  floor = w once w >= M = 0.01 (lock preserve); below
                        M no floor (normal admission)
                   +TF  the full BTC5m trajectory floor for every quote:
                        w >= M -> w; 0 <= w < M (incl. flat) -> w - 0.02;
                        w < 0 -> w (repair only)

Reward accounting (MODELED, never money) for every resting contract-second:
  E  fitted $ per resting contract-hour (14-18 Nov PAID+SKIPPED rows, live
     periods; reward_join.py) x live resting contract-hours, eligible
     markets only
  S  first-principles UPPER BOUND at the touch: 0.5 x pool / period_s x
     q / (touch_qty + q) per second (bid and ask sides normalised
     separately; the touch is the only competition counted, Target Size is
     assumed met -- both bounds favour us); live and day_of periods
Eligibility tiers from reward_join.py: OBSERVED / +FAMILY_INFERRED /
+NOT_LISTED_28NOV. Payable = UTC-day totals >= $1 (account x UTC period-end
day, all programmes pooled; the day of the market's last tape sample).

Placebo: for every policy that trades fewer contracts than its parent, the
parent with each would-be fill dropped at random, matched per half on
contracts, 20 seeds.
"""
import argparse
import collections
import csv
import glob
import gzip
import json
import math
import os
import random
import sys
from multiprocessing import Pool

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import floor_policy_sim as F  # noqa: E402
import winwin_opportunity as W  # noqa: E402

STEP_S = F.STEP_S
M_LOCK = 0.01
DIP = 0.02
AS_ADMIT = 0.005
SEEDS = 20
PERIOD_S_LIVE = {"cfb": 12600, "nfl": 11700, "nba": 9000, "nhl": 9000,
                 "atp": 7200, "itfwo": 5400, "itfme": 5400, "cs2": 3600,
                 "dota2": 3600, "valorant": 3600}
PERIOD_S_DAYOF = 43200
POLICIES = ["R1", "R2", "RC", "R1+LG", "RC+LG", "R1+TF", "RC+TF"]
PARENT = {"R1": "RC", "R2": "RC", "R1+LG": "R1", "RC+LG": "RC",
          "R1+TF": "R1", "RC+TF": "RC"}


# ------------------------------------------------------------ loader
def load(repo, sev, rc1, osdir):
    """floor_policy_sim.load plus the touch quantities (bq, aq)."""
    mk = F.load(repo, sev, rc1, osdir)
    store = collections.defaultdict(list)
    W.load_wallets(repo, store)
    W.load_sev(sev, store)
    W.load_rc1(rc1, store)
    for s, m in mk.items():
        r = sorted(store.get(s) or [], key=lambda x: x[0])
        if not r:
            m["bq"] = np.full(len(m["t"]), np.nan)
            m["aq"] = np.full(len(m["t"]), np.nan)
            continue
        tt = np.array([x[0] for x in r])
        bq = np.array([np.nan if x[2] is None else x[2] for x in r])
        aq = np.array([np.nan if x[4] is None else x[4] for x in r])
        j = np.clip(np.searchsorted(tt, m["t"], "right") - 1, 0, len(tt) - 1)
        ok = np.abs(tt[j] - m["t"]) <= 5.0
        m["bq"] = np.where(ok, bq[j], np.nan)
        m["aq"] = np.where(ok, aq[j], np.nan)
    return mk


def programmes(join_csv, cat_json):
    cat = json.load(open(cat_json))
    pp = cat["programme_params"]
    fitted = cat["rate_fit_14_18nov_usd_per_resting_contract_hour"]
    out = {}
    for r in csv.DictReader(open(join_csv)):
        if r["in_replay"] != "True":
            continue
        lg = r["family"].split("-")[1]
        fam_live = {"cfb": "cfb_t2_ml_live", "atp": "atp_wta_moneyline_live",
                    "nfl": "nfl_moneyline_live", "nhl": "nhl_regular_moneyline_live",
                    "nba": "nba_regular_moneyline_live", "itfwo": "itf_ml_live",
                    "itfme": "itf_ml_live", "cs2": "esports_moneyline_live",
                    "dota2": "esports_moneyline_live",
                    "valorant": "esports_moneyline_live"}.get(lg)
        fam_day = {"atp": "atp_wta_moneyline_day_of",
                   "nhl": "nhl_regular_moneyline_day_of",
                   "itfwo": "itf_moneyline_dayof", "itfme": "itf_moneyline_dayof",
                   "cs2": "esports_moneyline_pre_game",
                   "dota2": "esports_moneyline_pre_game",
                   "valorant": "esports_moneyline_pre_game"}.get(lg)
        live = None
        if r["live_pool"]:
            live = [float(r["live_pool"]), float(r["live_target"] or 0),
                    float(r["live_df"] or 0)]
            # the observed programme id (tier) for CFB
            pid = [x for x in r["programmes"].split(";") if "/live" in x]
            if pid:
                k = F_prog(pid[0].split("/")[0])
                if k in pp and "live" in pp[k]:
                    live = pp[k]["live"][:3]
        elif fam_live and fam_live in pp:
            live = pp[fam_live]["live"][:3]
        day = pp[fam_day]["day_of"][:3] if fam_day and fam_day in pp else None
        rk = "cfb_t?_ml_live|live" if lg == "cfb" else \
            ("%s|live" % fam_live if fam_live else None)
        out[r["slug"]] = {"basis": r["eligibility_basis"], "live": live,
                          "day_of": day, "league": lg,
                          "E_rate": fitted.get(rk) if rk else None,
                          "cfb_tier_known": lg != "cfb" or bool(r["live_pool"])}
    return out


def F_prog(pid):
    p = pid.split("_")
    return "_".join(x for x in p if not (x.isdigit() and len(x) == 8))


# ------------------------------------------------------------ simulator
class RSim(F.Sim):
    def __init__(self, m, policy, prog, seed=None, drop_p=0.0):
        super().__init__(m, "b", AS_ADMIT, seed=seed, drop_p=drop_p)
        self.rpol = policy
        base = policy.split("+")[0]
        self.Q = {"R1": 1.0, "R2": 2.0, "RC": 1e9}[base]
        self.floor_mode = policy.split("+")[1] if "+" in policy else None
        self.prog = prog
        self.acc = collections.Counter()

    def floor(self):
        """protected floor or None (no constraint)."""
        held = self.held()
        w = self.worst() if held else 0.0
        if self.floor_mode == "LG":
            return w if held and w >= M_LOCK else None
        if self.floor_mode == "TF":
            if held and w >= M_LOCK:
                return w
            if w >= 0:
                return w - DIP
            return w
        return None

    def want(self, i, T):
        m = self.m
        f = self.fair(i)
        out = {}
        live = [o for o in self.orders if o["dead_at"] is None]
        pend = [o for o in self.orders if o["dead_at"] is not None]
        fl = self.floor()
        oy, on = self.py - self.c(), self.pn - self.c()
        for side in ("YES", "NO"):
            px = round(m["b"][i] if side == "YES" else 1 - m["a"][i], 6)
            fs = f if side == "YES" else 1 - f
            e = fs - px - self.AS
            if e < -1e-12:
                continue
            # caps: other side's live orders and every pending order count;
            # this side's live order is the one being kept / replaced
            others = [o for o in live if o["side"] != side] + pend
            rest_cost = sum(o["px"] * o["q"] for o in others)
            room = (F.MKT_CAP - self.c() - rest_cost) / px
            ps = self.py if side == "YES" else self.pn
            po = self.pn if side == "YES" else self.py
            rs = sum(o["q"] for o in pend if o["side"] == side)
            imb_room = F.RESID_CAP / px - (ps + rs - po)
            q = min(self.Q, room, imb_room)
            if fl is not None:
                # 2-vertex budget: fills on `side` lower the OTHER outcome
                o_other = on if side == "YES" else oy
                spent = sum(o["px"] * o["q"] for o in pend if o["side"] == side)
                q = min(q, (o_other - fl - spent) / px)
            q = math.floor(max(q, 0.0) / F.QSTEP + 1e-9) * F.QSTEP
            if q >= F.QSTEP:
                out[side] = (px, round(q, 2), e, e)
            else:
                self.acc["withheld_" + ("floor" if fl is not None else "caps")] += 1
        return out

    def step(self, i, T):
        want = self.want(i, T)
        live = [o for o in self.orders if o["dead_at"] is None]
        cancels, places = [], []
        for side in ("YES", "NO"):
            cur = [o for o in live if o["side"] == side]
            wv = want.get(side)
            keep = None
            for o in cur:
                if wv is not None and keep is None and \
                        abs(o["px"] - wv[0]) < 1e-9 and o["q"] <= wv[1] + 1e-9:
                    keep = o          # same price, not above what is wanted
                else:
                    cancels.append(o)
            if wv is not None and keep is None:
                places.append({"side": side, "px": wv[0], "q": wv[1], "e": wv[2]})
        for o in cancels:
            o["dead_at"] = T + F.CANCEL_LAT_S
            self.log["cancels"] += 1
        for p in places:
            self.oid += 1
            self.orders.append({"side": p["side"], "px": p["px"], "q": p["q"],
                                "e": p["e"], "live_at": T + F.PLACE_LAT_S,
                                "dead_at": None, "placed_locked":
                                    self.locked_w() is not None, "id": self.oid})
            self.log["places"] += 1

    def reward_tick(self, i, T, dtw):
        m = self.m
        live_phase = bool(m["live"][i])
        P = self.prog
        per = P["live"] if live_phase else P["day_of"]
        L = PERIOD_S_LIVE.get(P["league"], 9000) if live_phase else PERIOD_S_DAYOF
        for o in self.orders:
            if o["live_at"] > T or (o["dead_at"] is not None and o["dead_at"] <= T):
                continue
            q = o["q"]
            key = "live" if live_phase else "pre"
            self.acc["ch_" + key] += q * dtw
            touch = m["b"][i] if o["side"] == "YES" else 1 - m["a"][i]
            k = int(round((touch - o["px"]) / m["tick"])) if m["tick"] else 0
            if k <= 0:
                self.acc["touch_ch_" + key] += q * dtw
            if live_phase and P["E_rate"]:
                self.acc["E_usd"] += P["E_rate"] * q * dtw
            if per is None:
                continue
            comp = m["bq"][i] if o["side"] == "YES" else m["aq"][i]
            if comp is None or (isinstance(comp, float) and math.isnan(comp)):
                self.acc["S_unknown_ch_" + key] += q * dtw
                continue
            df = per[2] or 0.3
            sc = (df ** max(k, 0)) * q
            share = sc / (float(comp) + sc)
            self.acc["S_usd_" + key] += 0.5 * per[0] / L * share * dtw * 3600
            self.acc["S_known_ch_" + key] += q * dtw
            self.acc["share_x_ch_" + key] += share * q * dtw

    def run(self):
        m = self.m
        t = m["t"]
        grid = np.arange(t[0], t[-1], STEP_S)
        idx = np.searchsorted(t, grid, "right") - 1
        prev_i, prev_T = 0, t[0]
        for T, i in zip(grid, idx):
            i = max(int(i), 0)
            self.fill_pass(prev_i, i + 1)
            self.orders = [o for o in self.orders
                           if o["dead_at"] is None or o["dead_at"] > T]
            self.reward_tick(i, T, (T - prev_T) / 3600.0)
            # sanity: the floor must hold at every fill state of what is out
            fl = self.floor()
            if fl is not None and self.floor_mode == "LG":
                fill = [(o["side"], o["px"], o["q"]) for o in self.orders]
                if len(fill) <= 8 and F.worst_vertices(
                        self.py, self.pn, self.c(), fill) < fl - 1e-9:
                    self.acc["floor_at_risk_steps"] += 1
            prev_T = T
            self.step(i, T)
            prev_i = i + 1
        self.fill_pass(prev_i, len(t))
        r = self.result()
        r.pop("fills")
        r["acc"] = dict(self.acc)
        r["day"] = F._utc(t[-1]).strftime("%Y-%m-%d")
        return r


# ------------------------------------------------------------ driver
_MK = _PG = None


def _init(mk, pg):
    global _MK, _PG
    _MK, _PG = mk, pg


def _job(a):
    slug, pol, seed, p = a
    return slug, pol, seed, p, RSim(_MK[slug], pol, _PG[slug], seed=seed,
                                    drop_p=p).run()


TIERS = {"OBSERVED": ("OBSERVED",),
         "INFERRED": ("OBSERVED", "FAMILY_INFERRED", "PRIOR_INFERRED"),
         "ALL": ("OBSERVED", "FAMILY_INFERRED", "PRIOR_INFERRED",
                 "NOT_LISTED_28NOV")}


def agg(rows, pg, tier="INFERRED"):
    ok = TIERS[tier]
    o = collections.Counter()
    for k in ("elig_markets", "elig_ch_live", "elig_touch_ch_live", "E_usd",
              "S_usd_live", "S_usd_pre", "S_known_ch_live", "S_unknown_ch_live",
              "share_x_ch_live"):
        o[k] = 0.0
    for s, r in rows:
        a = r["acc"]
        el = pg[s]["basis"] in ok
        o["markets"] += 1
        o["contracts"] += r["contracts"]
        o["settled"] += r["pnl"]
        o["pair"] += r["pair"]
        o["resid"] += r["resid"]
        o["ch_live"] += a.get("ch_live", 0)
        o["ch_pre"] += a.get("ch_pre", 0)
        o["survived_locks"] += r["survived"]
        o["survived_guar"] += r["final_w"] if r["survived"] else 0
        o["floor_at_risk_steps"] += a.get("floor_at_risk_steps", 0)
        if el:
            o["elig_markets"] += 1
            o["elig_ch_live"] += a.get("ch_live", 0)
            o["elig_touch_ch_live"] += a.get("touch_ch_live", 0)
            o["E_usd"] += a.get("E_usd", 0)
            o["S_usd_live"] += a.get("S_usd_live", 0)
            o["S_usd_pre"] += a.get("S_usd_pre", 0)
            o["S_known_ch_live"] += a.get("S_known_ch_live", 0)
            o["S_unknown_ch_live"] += a.get("S_unknown_ch_live", 0)
            o["share_x_ch_live"] += a.get("share_x_ch_live", 0)
    o["mean_touch_share_live"] = o["share_x_ch_live"] / o["S_known_ch_live"] \
        if o["S_known_ch_live"] else None
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in o.items()}


def payable(rows, pg, key, tier="INFERRED"):
    ok = TIERS[tier]
    d = collections.Counter()
    for s, r in rows:
        if pg[s]["basis"] in ok:
            a = r["acc"]
            v = a.get("E_usd", 0) if key == "E" else \
                a.get("S_usd_live", 0) + a.get("S_usd_pre", 0)
            d[r["day"]] += v
    return {k: round(v, 3) for k, v in sorted(d.items())}, \
        round(sum(v for v in d.values() if v >= 1.0), 3)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--sev", required=True)
    ap.add_argument("--rc1", required=True)
    ap.add_argument("--os", dest="osdir", required=True)
    ap.add_argument("--out", required=True)
    A = ap.parse_args()
    mk = load(A.repo, A.sev, A.rc1, A.osdir)
    pg = programmes(os.path.join(A.out, "market_join.csv"),
                    os.path.join(A.out, "catalogue_index.json"))
    slugs = sorted(s for s in mk if s in pg)
    cut = float(np.median([mk[s]["t"][0] for s in slugs]))
    half = {s: "H1" if mk[s]["t"][0] < cut else "H2" for s in slugs}
    print("markets %d, split %s" % (len(slugs), F._utc(cut)))
    jobs = [(s, p, None, 0.0) for s in slugs for p in POLICIES]
    with Pool(4, initializer=_init, initargs=(mk, pg)) as pool:
        res = pool.map(_job, jobs, chunksize=8)
    by = collections.defaultdict(dict)
    for s, p, _sd, _p, r in res:
        by[p][s] = r
    # placebo plans
    plan = {}
    for p, par in PARENT.items():
        for h in ("H1", "H2"):
            cp = sum(by[par][s]["contracts"] for s in slugs if half[s] == h)
            cx = sum(by[p][s]["contracts"] for s in slugs if half[s] == h)
            plan[(p, h)] = max(0.0, min(0.99, 1 - cx / cp)) if cp > 0 and cx < cp else 0.0
    pj = sorted({(PARENT[p], round(v, 3)) for (p, h), v in plan.items() if v > 0.005})
    jobs = [(s, par, sd, pr) for par, pr in pj for sd in range(SEEDS) for s in slugs]
    with Pool(4, initializer=_init, initargs=(mk, pg)) as pool:
        pres = pool.map(_job, jobs, chunksize=16)
    pby = collections.defaultdict(dict)
    for s, par, sd, pr, r in pres:
        pby[(par, round(pr, 3), sd)][s] = r

    groups = {"ALL": slugs, "H1": [s for s in slugs if half[s] == "H1"],
              "H2": [s for s in slugs if half[s] == "H2"]}
    for lg in sorted({pg[s]["league"] for s in slugs}):
        groups[lg] = [s for s in slugs if pg[s]["league"] == lg]
    sport_grp = {"tennis": ("atp", "itfwo", "itfme", "daviscup"),
                 "esports": ("cs2", "dota2", "valorant")}
    for g, lgs in sport_grp.items():
        groups[g] = [s for s in slugs if pg[s]["league"] in lgs]
        for h in ("H1", "H2"):
            groups[g + "|" + h] = [s for s in groups[g] if half[s] == h]
    for lg in ("cfb", "cbb", "nfl", "nhl"):
        for h in ("H1", "H2"):
            groups[lg + "|" + h] = [s for s in groups.get(lg, []) if half[s] == h]
    table = {}
    for g, ss in groups.items():
        if not ss:
            continue
        table[g] = {}
        for p in POLICIES:
            row = agg([(s, by[p][s]) for s in ss], pg)
            ob = agg([(s, by[p][s]) for s in ss], pg, "OBSERVED")
            row["OBSERVED_only"] = {k: ob[k] for k in (
                "elig_markets", "elig_ch_live", "E_usd", "S_usd_live", "S_usd_pre")}
            if p in PARENT:
                par = PARENT[p]
                hs = {half[s] for s in ss}
                if all(plan[(p, h)] <= 0.005 for h in hs):
                    row["placebo"] = "n/a: trades as many contracts as %s" % par
                else:
                    vals, cts = [], []
                    for sd in range(SEEDS):
                        tot = ct = 0.0
                        for s in ss:
                            pr = round(plan[(p, half[s])], 3)
                            r = by[par][s] if pr <= 0.005 else pby[(par, pr, sd)][s]
                            tot += r["pnl"]
                            ct += r["contracts"]
                        vals.append(tot)
                        cts.append(ct)
                    row["placebo"] = {
                        "parent": par, "settled_mean": round(float(np.mean(vals)), 3),
                        "p10_p90": [round(float(np.percentile(vals, 10)), 3),
                                    round(float(np.percentile(vals, 90)), 3)],
                        "contracts_mean": round(float(np.mean(cts)), 1),
                        "share_placebo_ge_policy": round(float(np.mean(
                            [v >= row["settled"] for v in vals])), 2)}
            table[g][p] = row
    pay = {}
    for p in POLICIES:
        rows = [(s, by[p][s]) for s in slugs]
        pay[p] = {k: dict(zip(("by_day", "payable_after_1usd"), payable(rows, pg, k)))
                  for k in ("E", "S")}
    # binding-constraint diagnostics for the size test (RC)
    diag = collections.Counter()
    for s in slugs:
        a = by["RC"][s]["acc"]
        diag["withheld_caps"] += a.get("withheld_caps", 0)
    touch = collections.defaultdict(list)
    for s in slugs:
        m = mk[s]
        lv = m["live"].astype(bool)
        x = np.concatenate([m["bq"][lv], m["aq"][lv]])
        x = x[~np.isnan(x)]
        if len(x):
            touch[pg[s]["league"]].append(float(np.median(x)))
    touch_med = {k: round(float(np.median(v)), 1) for k, v in touch.items()}
    out = {"params": {"STEP_S": STEP_S, "AS_ADMIT": AS_ADMIT, "M_LOCK": M_LOCK,
                      "DIP": DIP, "MKT_CAP": F.MKT_CAP, "RESID_CAP": F.RESID_CAP,
                      "PERIOD_S_LIVE": PERIOD_S_LIVE, "PERIOD_S_DAYOF": PERIOD_S_DAYOF,
                      "split_utc": str(F._utc(cut)), "seeds": SEEDS},
           "eligibility_by_league": {lg: dict(collections.Counter(
               pg[s]["basis"] for s in groups[lg])) for lg in
               sorted({pg[s]["league"] for s in slugs})},
           "median_live_touch_qty_by_league": touch_med,
           "table": table, "payable": pay, "diag": dict(diag)}
    json.dump(out, open(os.path.join(A.out, "reward_maker.json"), "w"), indent=1,
              default=lambda o: o.item() if hasattr(o, "item") else str(o))
    with gzip.open(os.path.join(A.out, "reward_maker_markets.jsonl.gz"), "wt") as f:
        for p in POLICIES:
            for s in slugs:
                r = dict(by[p][s])
                r.update(slug=s, policy=p, half=half[s], league=pg[s]["league"],
                         basis=pg[s]["basis"])
                f.write(json.dumps(r, default=lambda o: o.item()
                                   if hasattr(o, "item") else str(o)) + "\n")
    for g in ("ALL", "H1", "H2"):
        print("==", g)
        for p in POLICIES:
            x = table[g][p]
            print("  %-6s ct %6.1f settled %+7.3f eligCH %6.2f touchCH %6.2f E %.3f "
                  "S_live %.3f S_pre %.3f share %s | %s" % (
                      p, x["contracts"], x["settled"], x["elig_ch_live"],
                      x["elig_touch_ch_live"], x["E_usd"], x["S_usd_live"],
                      x["S_usd_pre"], x["mean_touch_share_live"],
                      x.get("placebo")))
    print(json.dumps(pay, indent=0)[:3000])
    print("touch", touch_med)


if __name__ == "__main__":
    main()
