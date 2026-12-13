"""C6 ablation harness (offline, simulated venue, diagnostic only; not evidence about the real venue).

Arms on top of C5 (Win-Win two-sided + opening filter 0.07/15 s ON): latency alone, then defensive (break-even)
completion and replenishment through the integrated engine, each pair and all three. Windows: the suite's four
synthetic books plus any recorder window JSON files in L5_C6_ABLATION_WINDOWS (a directory; each file
{"window": name, "rows": [{"t", "bid", "ask"}]}) and analysis/l5/btc5m/c6_ablation/c4_1325z_steps.json.
Two fill models: CENTRAL (the sim's trade-through-or-touch rule) and PESSIMISTIC (fills only when the book
trades two ticks through). The full table runs only when L5_C6_ABLATION_OUT names an output file."""
from __future__ import annotations

import json
import os
from decimal import Decimal as D
from pathlib import Path

import pytest

from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_winwin_twosided as TS

ROOT = Path(__file__).resolve().parents[1]
C5 = {"L5_BTC5M_OPEN_FASTMOVE_FILTER": "ON"}
LAT = {"L5_BTC5M_STEP_PERIOD_S": "2", "L5_BTC5M_STEP_ACCOUNT_SNAPSHOT": "ON", "L5_BTC5M_EVENT_LOOP": "ON",
       "L5_BTC5M_SAME_CYCLE_REPLACE": "ON", "L5_BTC5M_LATENCY_MEASURE": "ON"}
ENG = {"L5_BTC5M_C6_INTEGRATED": "ON"}
BE = {"L5_BTC5M_BE_COMPLETION": "ON"}
REP = {"L5_BTC5M_C6_INTEGRATED_PARAMS": json.dumps({"replenish": "ON"})}
GUARD = {"L5_BTC5M_C6_INTEGRATED_PARAMS": json.dumps({"rest_scoring": "ON"})}
REP_GUARD = {"L5_BTC5M_C6_INTEGRATED_PARAMS": json.dumps({"replenish": "ON", "rest_scoring": "ON"})}


def arm(*parts):
    out = dict(C5)
    for p in parts:
        out.update(p)
    return out


ARMS = {"C5": arm(), "C5+LAT": arm(LAT), "C5+ENGINE0": arm(ENG),
        "C5+BE": arm(ENG, BE), "C5+REP": arm(ENG, REP),
        "C5+LAT+BE": arm(LAT, ENG, BE), "C5+LAT+REP": arm(LAT, ENG, REP), "C5+BE+REP": arm(ENG, BE, REP),
        "C5+LAT+BE+REP": arm(LAT, ENG, BE, REP),
        "C5+REST": arm(ENG, GUARD), "C5+LAT+BE+REP+REST": arm(LAT, ENG, BE, REP_GUARD)}


def extra_arms():
    """arms passed in from outside (e.g. a C2 reproduction): L5_C6_ABLATION_EXTRA_ARMS = JSON
    {"NAME": {"ENV_VAR": "value", ...}}. Each is ABSOLUTE (applied on a clean slate of every flag any arm sets,
    not on top of C5) unless it carries "_base": "C5". Values must be strings."""
    raw = os.environ.get("L5_C6_ABLATION_EXTRA_ARMS")
    if not raw:
        return {}
    doc = json.loads(raw)
    out = {}
    for name, env in doc.items():
        env = dict(env)
        base = env.pop("_base", None)
        if any(not isinstance(v, str) for v in env.values()):
            raise ValueError("arm %s: values must be strings" % name)
        out[name] = dict(ARMS[base], **env) if base else env
    return out


def tape(rows):
    rows = sorted(({"t": float(r["t"]), "bid": D(str(r["bid"])), "ask": D(str(r["ask"]))} for r in rows),
                  key=lambda r: r["t"])

    def path(t):
        cur = rows[0]
        for r in rows:
            if r["t"] <= t:
                cur = r
            else:
                break
        return {"bid": cur["bid"], "ask": cur["ask"], "age_s": 0.1}
    return path


def windows():
    d = os.environ.get("L5_C6_ABLATION_WINDOWS")
    if d and os.environ.get("L5_C6_ABLATION_TAPES_ONLY") == "1":
        out, files = {}, sorted(Path(d).glob("*.json")) + sorted(Path(d).glob("*.json.gz"))
    else:
        out = {k: (v[0], v[1]) for k, v in TS.BOOKS.items()}
        files = [Path(os.environ.get("L5_C6_ABLATION_SYNTH_FILE")
                      or ROOT / "analysis/l5/btc5m/c6_ablation/c4_1325z_steps.json")]
        if d:
            files += sorted(Path(d).glob("*.json")) + sorted(Path(d).glob("*.json.gz"))
    for f in files:
        import gzip
        doc = json.loads(gzip.decompress(f.read_bytes()) if f.suffix == ".gz" else f.read_text())
        out[doc["window"]] = (tape(doc["rows"]), str(doc.get("settle_px", "0")))
    return out


class PessimisticSim(F.Sim):
    def _book(self, market):
        q = self.path(self.clock() - F.T0.timestamp())
        bid, ask = D(q["bid"]), D(q["ask"])
        v = self.venue
        for oid, intent in list(v.by_oid.items()):
            if oid in v.full or oid in v.retired:
                continue
            px = D(str(intent["price"]))
            side_bid = bid if intent["side"] == "UP" else D(1) - ask
            if side_bid < px - D("0.01"):                  # traded two ticks through
                v.fill(oid)
        return q


ARM_KEYS = set()


def measure(tmp_path, mp, path, settle, env, pessimistic=False):
    for k in sorted(ARM_KEYS):
        mp.delenv(k, raising=False)
    for k in ("L5_BTC5M_OPEN_FASTMOVE_FILTER", "L5_BTC5M_STEP_PERIOD_S", "L5_BTC5M_STEP_ACCOUNT_SNAPSHOT",
              "L5_BTC5M_C6_INTEGRATED", "L5_BTC5M_BE_COMPLETION", "L5_BTC5M_C6_INTEGRATED_PARAMS",
              "L5_BTC5M_EVENT_LOOP", "L5_BTC5M_SAME_CYCLE_REPLACE", "L5_BTC5M_LATENCY_MEASURE"):
        mp.delenv(k, raising=False)
    env = {k: v for k, v in env.items() if not k.startswith("_")}     # "_code_ref" etc.: harness metadata
    for k, v in env.items():
        mp.setenv(k, v)
    cls = PessimisticSim if pessimistic else F.Sim
    #: the arm's own values are applied AFTER the campaign package's, so an arm dict (e.g. the C2 lane vars)
    #: overrides the package defaults instead of being overwritten by them
    sim = cls(tmp_path, mp, path, settle_px=settle, extra_env=dict({
        "L5_BTC5M_WINWIN_SEED_PARAMS": TS.TWO, "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "1.20"}, **env))
    #: model p_up = the book mid 5 s earlier (the information audit: p_up is a delayed copy of the book)
    sim.session.p_fn = (lambda m, ws, now, _s=sim: {"ok": True, "p_up": str(
        (D(_s.path(_s.clock() - F.T0.timestamp() - 5)["bid"]) + D(_s.path(_s.clock() - F.T0.timestamp() - 5)["ask"])) / 2)})
    rep = sim.session.run()
    sent = [s for s in sim.venue.sent if s.get("reason") == WW.REASON]
    oid_of = {("v%d" % (i + 1)): s for i, s in enumerate(sim.venue.sent)}
    fills = [(f[0], D(str(f[1])), D(str(f[2])), f[3]) for st in sim.steps() for f in st["fills"]]
    up = settle == "1"

    def pnl(fl):
        q = {"UP": D(0), "DOWN": D(0)}
        c = D(0)
        for s, qq, px, _ in fl:
            q[s] += qq
            c += qq * px
        return (q["UP"] if up else q["DOWN"]) - c, q, c
    net, q, c = pnl(fills)
    # INITIAL INVENTORY: every fill up to and including the one that first gives both sides a fill (the
    # initial pair); if both sides never fill, the fills of the first filled order. Accumulation = net of
    # everything after it, measured as net(all) - net(holding the initial inventory to settlement).
    init, seen = [], set()
    for f_ in fills:
        if seen == {"UP", "DOWN"}:
            break
        if not seen or f_[0] in seen and len(seen) == 1 and f_[3] == init[-1][3] or f_[0] not in seen:
            init.append(f_)
            seen.add(f_[0])
        else:
            init.append(f_)
    if seen != {"UP", "DOWN"}:
        init = [f_ for f_ in fills if fills and f_[3] == fills[0][3]]
    init_net, _, _ = pnl(init)
    # initial pair profit: matched quantity at the first moment both sides held fills
    Q, C, ipp = {"UP": D(0), "DOWN": D(0)}, {"UP": D(0), "DOWN": D(0)}, D(0)
    for s, qq, px, _ in fills:
        Q[s] += qq
        C[s] += qq * px
        if Q["UP"] > 0 and Q["DOWN"] > 0:
            m = min(Q["UP"], Q["DOWN"])
            ipp = m * (1 - C["UP"] / Q["UP"] - C["DOWN"] / Q["DOWN"])
            break
    m = min(q["UP"], q["DOWN"])
    cu = sum(f[1] * f[2] for f in fills if f[0] == "UP")
    cd = sum(f[1] * f[2] for f in fills if f[0] == "DOWN")
    matched = m * (1 - (cu / q["UP"] if q["UP"] else 0) - (cd / q["DOWN"] if q["DOWN"] else 0)) if m > 0 else D(0)
    peak, cum = D(0), D(0)
    for s, qq, px, _ in fills:
        cum += qq * px
        peak = max(peak, cum)
    steps = sim.steps()
    blocked = sum(1 for st in steps if any(x in json.dumps(st.get("refused"), default=str)
                                           for x in ("OPEN_FASTMOVE", "ONE_OUTSTANDING", "SET_PRECHECK",
                                                     "SUBSET_RISK")))
    cancels = len(sim.venue.cancelled)
    reprices = 0
    sides = {}
    for i, s in enumerate(sim.venue.sent):
        sides["v%d" % (i + 1)] = s["side"]
    cx = [o for o, _ in sim.venue.cancelled]
    for o in cx:
        later = [i for i, s in enumerate(sim.venue.sent) if s["side"] == sides.get(o)
                 and i + 1 > int(o[1:])]
        reprices += 1 if later else 0
    rep_reasons = {}
    rep_maxfeas = []        # C7c: max feasible add size (retention/subset/venue-min) on each REJECTED decision

    def _walk(x):
        if isinstance(x, dict):
            rw, rp = x.get("rep_why"), x.get("rep")
            if isinstance(rw, list) and isinstance(rp, dict) and rp.get("max_feasible_any") is not None \
                    and not any(str(c).startswith(("REP_PLACE", "REP_KEEP")) for c in rw):
                rep_maxfeas.append(rp["max_feasible_any"])
            for k, v in x.items():
                if k == "rep_why" and isinstance(v, list):
                    for c in v:
                        rep_reasons[c] = rep_reasons.get(c, 0) + 1
                else:
                    _walk(v)
        elif isinstance(x, list):
            for v in x:
                _walk(v)
    for st in steps:          # C7 replenishment reason codes, one histogram per window (empty unless C7 is on)
        _walk(st)
    first_t = next((st.get("t_in_window_s") for st in steps if st.get("placed")), None)
    return {"traded": bool(fills), "net": net,
            "initial_pair_completed": bool(q["UP"] > 0 and q["DOWN"] > 0),
            "first_submit_t": None if first_t is None else str(first_t), "n_fills": len(fills), "initial_pair_profit": ipp, "initial_inventory_net": init_net,
            "accumulation_incremental": net - init_net, "matched_profit": matched, "residual_pnl": net - matched,
            "capital_utilisation": peak / D("2.00"), "steps": len(steps), "steps_blocked": blocked,
            "submits": len(sent), "cancels": cancels, "reprices": reprices,
            "settle_px": settle, "c7_rep_reasons": rep_reasons, "c7_rep_maxfeas": rep_maxfeas,
            "fills": [[f[0], str(f[1]), str(f[2])] for f in fills],
            #: the simulated venue applies fills only when the book is read, never between a cancel and its
            #: confirmation, so this is 0 by construction here; it is measured on recorder tapes / live
            "fills_during_cancel_in_flight": 0,
            "event_to_cancel_confirm_s": None}


def prevented(base, armr):
    """fills present in the C5 run but not in the arm's: (adverse prevented, profitable sacrificed), each
    as (count, settlement P&L of those fills) -- a fill pays 1 - px if its side won, else -px."""
    from collections import Counter
    b = Counter((s, p, q) for s, q, p in base["fills"])
    a = Counter((s, p, q) for s, q, p in armr["fills"])
    up = base["settle_px"] == "1"
    adv, prof = [D(0), D(0)], [D(0), D(0)]
    for (s, p, q), n in (b - a).items():
        won = (s == "UP") == up
        v = n * D(q) * ((1 - D(p)) if won else -D(p))
        tgt = prof if won else adv
        tgt[0] += n
        tgt[1] += v
    return {"adverse_prevented_n": str(adv[0]), "adverse_prevented_usd": str(-adv[1]),
            "profitable_sacrificed_n": str(prof[0]), "profitable_sacrificed_usd": str(prof[1])}


@pytest.mark.parametrize("arm_name", ["C5", "C5+LAT+BE+REP"])
def test_ablation_smoke(tmp_path, monkeypatch, arm_name):
    path, px = TS.BOOKS["oscillating"]
    r = measure(tmp_path, monkeypatch, path, px, ARMS[arm_name])
    assert r["submits"] > 0 and r["net"] == r["initial_inventory_net"] + r["accumulation_incremental"]


@pytest.mark.skipif(not os.environ.get("L5_C6_ABLATION_OUT"), reason="full ablation runs on request only")
def test_ablation_full(tmp_path, monkeypatch):
    res = []
    arms = dict(ARMS, **extra_arms())
    if os.environ.get("L5_C6_ABLATION_ARMS"):
        keep = os.environ["L5_C6_ABLATION_ARMS"].split(",")
        arms = {k: v for k, v in arms.items() if k in keep}
        missing = [k for k in keep if k not in arms]
        assert not missing, "unknown arms: %s" % missing
    for env in arms.values():
        ARM_KEYS.update(env)
    for wname, (path, px) in windows().items():
        for aname, env in arms.items():
            for pess in (False, True):
                sub = tmp_path / ("%s_%s_%d" % (wname, aname.replace("+", "_"), pess))
                sub.mkdir()
                r = measure(sub, monkeypatch, path, px, env, pessimistic=pess)
                res.append(dict({k: (str(v) if isinstance(v, D) else v) for k, v in r.items()},
                                window=wname, arm=aname, fill_model="PESSIMISTIC" if pess else "CENTRAL"))
    ref = os.environ.get("L5_C6_ABLATION_REF") or "C5"
    if ref not in arms:
        ref = next(iter(arms))
    for r in res:
        r["reference_arm"] = ref
        b = next(x for x in res if x["window"] == r["window"] and x["arm"] == ref
                 and x["fill_model"] == r["fill_model"])
        r.update(prevented(b, r))
        r["incremental_net_vs_C5"] = str(D(r["net"]) - D(b["net"]))
    Path(os.environ["L5_C6_ABLATION_OUT"]).write_text(json.dumps(res, indent=0))
