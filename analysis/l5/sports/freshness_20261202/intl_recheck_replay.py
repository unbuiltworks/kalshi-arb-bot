"""MIN-POR 2 Dec: PMUS_BEST_BID_INTL_RECHECK counterfactual on the recorded
log (OFFLINE, SIMULATED; one game, no confidence interval).

Question: which resting best-bid / ladder bids would the event-driven intl
re-check have cancelled BEFORE their fill, and what is the settled effect
under the same fill model as the trend replay (minpor_trend_replay.run:
a kept order fills exactly as observed, a cancelled one never fills,
nothing is invented; hedges capped at the counterfactual unpaired
quantity)?

Intl observations between steps (YES mid, stamped at log time minus the
logged intl age when one is logged):
  * RN1_CANCEL.fair_mid (intl:ws source, fair_age_s <= 15);
  * XV_PAPER_ENTRY fv_bid/fv_ask (fv_age_s);
  * LIVE_FAIR by_source.intl.mid (ok lines; at step instants);
  * BEST_BID_QUOTE acq.fair_p (at step instants: the step already judged
    the bid there, so these only VALIDATE the admission model below and
    never trigger a counterfactual cancel).
The real hook sees EVERY intl move; the log holds a sparse subset, so the
counterfactual is a LOWER bound on what the hook would catch.

Admission at an observation (simple profile as configured in MIN-POR:
conservative fair, fresh_fair off): fair_c = p - half (YES) or 1 - p - half
(NO), half = the latest step's band half-width for that side (BEST_BID_QUOTE
admission.fair vs acq.fair_p), net = fair_c - px - fee - as, fails when
net < min_edge (all from the order's own decision record). Pairing bids
(acq.pairing) are kept, as in the engine. A failing bid is cancelled at
t_obs + latency (default 0.5 s; sensitivity 0 / 1 / 2 s); it is removed
when that is before its venue fill time.

Run from the repository root:
  MINPOR_SCRIPTS=<scratch>/minpor/scripts \\
  MINPOR_TREND_OUT=<dir> python3 \\
  analysis/l5/sports/freshness_20261202/intl_recheck_replay.py
"""
import collections
import io
import contextlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.getcwd(),
                                "analysis/l5/sports/minpor_trend"))
with contextlib.redirect_stdout(io.StringIO()):
    import minpor_trend_replay as TR            # noqa: E402
from cf import ORD, OL, ev, D                    # noqa: E402

OUT = os.environ.get("RECHECK_OUT",
                     "analysis/l5/sports/freshness_20261202") + "/"


def observations(stamp_age=True):
    obs = []                       # (t, yes_mid, kind)
    for j in ev:
        k, t = j["_kind"], j["_t"]
        if k == "RN1_CANCEL" and j.get("fair_mid") is not None and \
                str(j.get("fair_source") or "").startswith("intl") and \
                float(j.get("fair_age_s") or 99) <= 15:
            a = float(j.get("fair_age_s") or 0) if stamp_age else 0.0
            obs.append((t - a, D(str(j["fair_mid"])), "rn1_cancel"))
        elif k == "XV_PAPER_ENTRY" and j.get("source") == "intl" and \
                j.get("fv_bid") is not None and j.get("fv_ask") is not None:
            a = float(j.get("fv_age_s") or 0) if stamp_age else 0.0
            obs.append((t - a, (D(str(j["fv_bid"])) +
                                D(str(j["fv_ask"]))) / 2, "xv_paper"))
        elif k == "LIVE_FAIR" and j.get("ok"):
            i = (j.get("by_source") or {}).get("intl") or {}
            if i.get("mid") is not None:
                a = float(i.get("age_s") or 0) if stamp_age else 0.0
                obs.append((t - a, D(str(i["mid"])), "live_fair"))
        elif k == "BEST_BID_QUOTE" and (j.get("acq") or {}).get("fair_p"):
            obs.append((t, D(j["acq"]["fair_p"]), "step"))
    obs.sort(key=lambda x: x[0])
    return obs


HALF = []                          # (t, side, half)
for j in ev:
    if j["_kind"] != "BEST_BID_QUOTE":
        continue
    fp = (j.get("acq") or {}).get("fair_p")
    for s in ("YES", "NO"):
        a = (j.get("admission") or {}).get(s) or {}
        if fp and a.get("fair"):
            f, p = D(a["fair"]), D(fp)
            HALF.append((j["_t"], s, (p - f) if s == "YES" else (1 - f - p)))


def half_at(t, side, dflt):
    h = dflt
    for t_, s_, v in HALF:
        if t_ > t:
            break
        if s_ == side:
            h = v
    return h


def admit(o, p, t):
    dflt = None
    if o["fair"] is not None and o["fp"] is not None:
        dflt = (o["fp"] - o["fair"]) if o["side"] == "YES" else \
            (1 - o["fair"] - o["fp"])
    half = half_at(t, o["side"], dflt)
    if half is None:
        return None
    fc = (p - half) if o["side"] == "YES" else (1 - p - half)
    net = fc - o["px"] - o["fee"] - o["as"]
    return net >= o["min_edge"], net


def fill_t(o):
    f = o["fill"]
    return f["_t"] - float(f.get("seen_late_s") or 0)


def classify(lat=0.5, stamp_age=True):
    obs = observations(stamp_age)
    out, rows, val = {}, [], collections.Counter()
    for oid, o in OL:
        st = {"block": False, "cancel_t": None, "state": "irc"}
        out[oid] = st
        if o["hedge"] or o["fair"] is None:
            continue
        end = fill_t(o) if "fill" in o else o["end"]
        if end is None:
            continue
        first = None
        for t, p, kind in obs:
            if t <= o["t"] or t > end:
                continue
            r = admit(o, p, t)
            if r is None:
                continue
            ok, net = r
            if kind == "step":
                # validation only: did the engine keep the bid here?
                cancelled_here = any(
                    abs(c["_t"] - t) < 2.0 and
                    "admission" in str(c.get("reason"))
                    for c in o["bbc"])
                val[("model_ok" if ok else "model_fail",
                     "engine_cancel" if cancelled_here else "engine_kept")] \
                    += 1
                continue
            if not ok and first is None:
                first = (t, p, kind, net)
        if first is not None and first[0] + lat < end:
            st["cancel_t"] = first[0] + lat
        rows.append(dict(
            oid=oid, t=o["ts"][11:19], side=o["side"], px=str(o["px"]),
            stage=o["stage"], filled="fill" in o,
            rest_s=round(end - o["t"], 2),
            first_fail_kind=None if first is None else first[2],
            first_fail_after_s=None if first is None
            else round(first[0] - o["t"], 2),
            fail_net=None if first is None else str(first[3]),
            lead_before_end_s=None if first is None
            else round(end - first[0], 2),
            cancelled_before_fill=st["cancel_t"] is not None and
            "fill" in o))
    return out, rows, val


def bound_cls(mode):
    """UPPER-BOUND sensitivities from FILL_MARKOUT.fair_before (intl side
    fair - px, read when the bot SAW the fill, median ~1.8 s AFTER it, so
    it includes post-fill moves). They assume the intl move that shows at
    fill-seen time arrived early enough before the fill for the hook to
    cancel: 'through' = fair_before <= 0 (intl at/through our price);
    'admission' = fair_before - half - fee - as < min_edge (conservative
    admission would fail). Not evidence of a pre-fill move."""
    fb = {j.get("order_id"): j for j in ev if j["_kind"] == "FILL_MARKOUT"}
    out, n = {}, 0
    for oid, o in OL:
        st = {"block": False, "cancel_t": None, "state": "ub"}
        out[oid] = st
        if o["hedge"] or "fill" not in o or oid not in fb or \
                fb[oid].get("fair_before") is None or o["fair"] is None:
            continue
        f = D(str(fb[oid]["fair_before"]))
        half = (o["fp"] - o["fair"]) if o["side"] == "YES" else \
            (1 - o["fair"] - o["fp"])
        hit = f <= 0 if mode == "through" else \
            f - half - o["fee"] - o["as"] < o["min_edge"]
        if hit:
            st["cancel_t"] = fill_t(o) - 1e-6
            n += 1
    return out, n


if __name__ == "__main__":
    res = {}
    cls, rows, val = classify()
    nonhedge = [r for r in rows]
    filled = [r for r in rows if r["filled"]]
    hit = [r for r in rows if r["cancelled_before_fill"]]
    hit_unf = [r for r in rows if not r["filled"] and
               r["first_fail_kind"] is not None and
               r["lead_before_end_s"] is not None and
               r["lead_before_end_s"] > 0.5]
    print("SIMULATED -- one game (MIN-POR 2 Dec), no CI")
    print("non-hedge resting bids evaluated:", len(nonhedge),
          " filled:", len(filled))
    print("would be cancelled before their fill (lat 0.5 s):", len(hit))
    for r in hit:
        print("   ", r)
    print("unfilled bids cancelled earlier than actual end:", len(hit_unf))
    print("admission-model validation at step instants:", dict(val))
    V = collections.OrderedDict()
    V["actual"] = lambda: TR.run(cls, "actual")
    for lat in (0.0, 0.5, 1.0, 2.0):
        c_, _r, _v = classify(lat=lat)
        V["recheck lat %.1f s" % lat] = (lambda c_=c_: TR.run(c_, "trend"))
    c_, _r, _v = classify(lat=0.5, stamp_age=False)
    V["recheck lat 0.5 s, log-time stamps"] = lambda: TR.run(c_, "trend")
    V["recheck lat 0.5 s + pair-cap hedge sens."] = \
        lambda: TR.run(cls, "trend", cap_hedge=True)
    V["recheck + avg-down gate R=0.01 (ref)"] = \
        lambda: TR.run(cls, "trend", avg_R=D("0.01"))
    for m_ in ("through", "admission"):
        c2, n2 = bound_cls(m_)
        print("UPPER BOUND '%s': %d filled bids treated as cancelled" %
              (m_, n2))
        V["UPPER BOUND fair_before %s (%d fills)" % (m_, n2)] = \
            (lambda c2=c2: TR.run(c2, "trend"))
    tcls = TR.classify(TR.CFG)
    both = {k: dict(tcls[k], cancel_t=tcls[k]["cancel_t"] or
                    cls[k]["cancel_t"]) for k in tcls}
    V["trend (ref)"] = lambda: TR.run(tcls, "trend")
    V["trend + recheck"] = lambda: TR.run(both, "trend")
    print("\n| variant | settled | pair | residual | fills | YES/NO |"
          " max worst (fills) | max worst (+resting) |")
    print("|---|---|---|---|---|---|---|---|")
    for nm, fn in V.items():
        r = fn()
        res[nm] = {k: (str(v) if isinstance(v, D) else v)
                   for k, v in r.items() if k not in ("dec", "fl")}
        print("| %s | %+.4f | %+.4f | %+.4f | %d | %s / %s | %.4f | %.4f |"
              % (nm, r["total"], r["pair"], r["resid"], r["fills"], r["Y"],
                 r["N"], r["max_worst_fills"], r["max_worst"]))
    json.dump(dict(label="SIMULATED", variants=res, rows=rows,
                   validation={"%s|%s" % k: v for k, v in val.items()}),
              open(OUT + "intl_recheck_result.json", "w"), indent=1,
              default=str)
