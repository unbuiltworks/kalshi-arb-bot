"""BTC5m INDEPENDENT ACCUMULATION V1: ECONOMICS COMPARISON OF THE ALLOWED CONFIGURATIONS (offline).

EVERY FIGURE THIS MODULE PRODUCES IS SIMULATED. Scripted or seeded books on the simulated venue, fills granted
by a stated maker fill model, a scripted or modeled settlement. None is a trading result, none is a profit or a
loss of the account, none is evidence of a fill rate, a queue position or an expectation. It reads nothing
live, arms nothing and changes no setting.

WHAT IS COMPARED. The twelve allowed configurations: an order cap of 4, 12, 20 or 30 risk-adding sends a
window x the 50% retention rule applying from any positive locked worst case ("0"), or only from 0.05 or
0.10 USD of it. (4, "0") is the default package (signed 94437d0a0); the other eleven are RESEARCH VARIANTS.
Each configuration's arm set is the one the package tool writes for it, and each window runs the production
Session, executor and planner (`tests/l5_btc5m_independent_admission.run`) -- no rule is re-implemented here.
Dollar limits, the 0.10 modeled downside, the clips, the 0.20 one-sided cap and the cutoffs are identical in
all twelve.

IDENTICAL PATHS. Every configuration sees the same market paths:
  NAMED     sustained trends (one-way down / up), a slow single reversal and its mirror, a fast single
            reversal and its mirror, slow repeated reversals and mirror, fast repeated reversals and mirror,
            and a quiet market. The trading on a path does not depend on which side settles, so each named
            path is run once and BOTH settlement payoffs are reported, with `path_points_to`: the outcome
            the path's own final price points to. THE TWO PAYOFFS MUST NOT BE AVERAGED: a maker bid is filled
            on the side the market is selling, so the side held is correlated with the losing outcome (on
            trend_down the positive column is the outcome OPPOSITE to the path's own trend).
  SEEDED    `seeded_path(i, grid)`: ONE model, N independent paths (80 by default). X on a 5 s grid,
            X_0 = 0, X_{k+1} = X_k + sqrt(5) * z, z ~ N(0,1); UP mid(t) = Phi(X_t / sqrt(300 - t)) clipped to
            0.03..0.97 on the cent grid, bid = mid - 0.01, ask = mid + 0.01; UP wins iff X_300 > 0. A
            martingale by construction: no edge and no adverse selection beyond the fill rule itself.
            The code carries a historical scale factor ("vol", 0.003 or 0.006) only so that the 80 paths are
            bit-for-bit the ones of the first run: volatility cancels exactly out of X / (vol * sqrt(rem)).
            It is NOT a parameter of the model and nothing here tests robustness across a volatility.

WHAT THE SEEDED COMPARISON CAN AND CANNOT SAY.
  * THE SEEDED RANKING IS A CONTRACT-COUNT RANKING BY CONSTRUCTION AND IS NOT EVIDENCE ON PROFITABILITY.
    On a martingale the expected net of ANY configuration is exactly
        sum over fills of  quantity x (model probability of the bought side at the fill poll - fill price)
    less commissions. A THROUGH fill happens only when the ask is at or below the order's price, so that
    term is negative for every fill: more contracts always means a more negative expectation, and no
    configuration can show an improvement. `model_expected` is that sum, reported beside the realized net.
    Realized means carry settlement noise (se about 0.005 to 0.007 at n = 80) that the expectation does not.
  * THE LEVEL DEPENDS ON THE POLLING GRID. With fills checked only at the 5 s steps, and the mid moving about
    5 cents (sd) a step near 0.50, a fill is several cents adverse. The FINE GRID sensitivity (`grid` 1) keeps
    the same 5 s path points (and so the same settlements and the same books at every step the strategy
    acts on), fills in the four seconds between them by a Brownian bridge, and applies the fill rule every
    second: a resting bid then fills on prices the step loop never sees. It is a second stated assumption
    about fills, not a measurement; the true cost of a resting bid is not known offline.
  * Only the NAMED paths can show a benefit of more accumulation, and their real-world mix is unknown.

FILL MODELS (both the admission set's own `apply_fills`; nothing is filled because the strategy wants it):
  THROUGH   a resting bid fills only when the modeled market offers at or through its price.
  TOUCH     THROUGH, plus: when the modeled bid has fallen to the order's price, 0.05 contracts a poll trade
            there after 0.10 contracts queued ahead (0.05 a poll with no queue when the order is alone at its
            price). A stated assumption, not a measurement.

FEES. 0 is the maker commission every venue row recorded in this repository states for our post-only orders,
at sizes 0.05 and larger. It is NOT verified at the strategy's 0.10 size by an explicit per-execution
commission tied to a maker flag, and NOT verified at all at 0.01-0.02 (dust) sizes -- exactly the sizes the
higher caps send about two orders of a window at. Every "fee 0" table carries that tag. The flat 0.002 and
0.01 an order and the 100 basis points of filled notional are SENSITIVITIES: no venue row states any of
them for a maker fill. The venue records its maker fee as a basis-point rate (makerCommissionsBasisPoints),
so the notional-proportional shape is the relevant one; the flat shapes are far harsher at these sizes
(0.01 on a 0.10-contract fill is 10 cents a contract).
"""
from __future__ import annotations

import contextlib
import functools
import io
import json
import math
import random
import shutil
import statistics
import tempfile
from decimal import Decimal as D
from typing import Any, Dict, List, Optional, Tuple

from tests import l5_btc5m_independent_admission as IA
from tests import l5_btc5m_inventory_first_admission as IFA

LABEL = "SIMULATED (not a trading result)"
OFFLINE_ONLY = "INDEPENDENT_RESEARCH_VARIANT_OFFLINE_ONLY"
UP, DOWN = IA.UP, IA.DOWN
ZERO, TICK = D("0"), D("0.01")
CAPS = (4, 12, 20, 30)
ACTIVATIONS = ("0", "0.05", "0.10")
CONFIGS: Tuple[Tuple[int, str], ...] = tuple((c, a) for c in CAPS for a in ACTIVATIONS)
BASELINE = (4, "0")
FEES = (None, "0.002", "0.01", "bps100")
FEE_LABEL = {None: "0 (as recorded on venue rows at 0.05+; no per-execution commission tied to an explicit "
                   "maker flag is recorded at the strategy's 0.10 size; unverified at 0.01-0.02 dust sizes)",
             "0.002": "SENSITIVITY 0.002 flat an order (not a venue fee)",
             "0.01": "SENSITIVITY 0.01 flat an order (not a venue fee)",
             "bps100": "SENSITIVITY 100 basis points of filled notional (not a venue fee)"}
FEE_BPS = {"bps100": "100"}
FILLS: Dict[str, Optional[Dict[str, str]]] = {
    "THROUGH": None, "TOUCH": {"touch_qty": "0.05", "queue_ahead": "0.10"}}
#: historical scale factors of the first run's seeding; volatility cancels out of the model (docstring)
_HIST = (0.003, 0.006)
PATHS = 80
#: seconds between two applications of the fill rule: 5 = at the strategy's own steps only; 1 = every second
STEP_S = {5: 5.0, 1: 1.0}
DUST = D("0.02")            # an order of at most this many contracts is counted as a dust send

FAST_REV = IA.lin([(0, .50), (20, .40), (45, .64), (300, .64)])
NAMED: Dict[str, Tuple[str, Any]] = {
    #: name: (shape, path)
    "trend_down": ("sustained trend", IA.ONE_WAY_DOWN),
    "trend_up": ("sustained trend", IA.mirror(IA.ONE_WAY_DOWN)),
    "slow_reversal": ("slow reversal", IA.SINGLE_REV),
    "slow_reversal_mirror": ("slow reversal", IA.mirror(IA.SINGLE_REV)),
    "fast_reversal": ("fast reversal", FAST_REV),
    "fast_reversal_mirror": ("fast reversal", IA.mirror(FAST_REV)),
    "repeated_slow": ("repeated reversals", IA._tri(.50, .14, 30)),                        # noqa: SLF001
    "repeated_slow_mirror": ("repeated reversals", IA.mirror(IA._tri(.50, .14, 30))),      # noqa: SLF001
    "repeated_fast": ("repeated reversals", IA._tri(.50, .08, 10)),                        # noqa: SLF001
    "repeated_fast_mirror": ("repeated reversals", IA.mirror(IA._tri(.50, .08, 10))),      # noqa: SLF001
    "quiet": ("quiet", IA.lin([(0, .50), (300, .50)])),
}


def _coarse(i: int):
    """(X on the 5 s grid, the historical scale) of seeded path `i`; paths 0..79 are the first run's."""
    seed, vol = (i % 40, _HIST[i // 40]) if i < 80 else (i, _HIST[0])
    r = random.Random(seed * 1000003 + int(round(vol * 1e6)))
    xs = [0.0]
    for _ in range(60):
        xs.append(xs[-1] + vol * math.sqrt(5) * r.gauss(0, 1))
    return xs, vol


def seeded_path(i: int, grid: int = 5):
    """(book, settle) of seeded path `i` of the stated model (module docstring). Deterministic. `grid` 5: the
    book changes at the 5 s points only. `grid` 1: the SAME 5 s points (same settlement, same book at every
    multiple of 5 s) with the four seconds between two of them filled in by a Brownian bridge, so the book
    changes every second. `book.p(t)` is the model's exact probability that UP wins, at the book of time t."""
    if grid not in STEP_S:
        raise ValueError("grid must be one of %s" % sorted(STEP_S))
    xs, vol = _coarse(i)
    if grid == 5:
        def prob(t):
            k = min(59, max(0, int(t // 5)))
            rem = max(5.0, 300 - 5 * k)
            return 0.5 * (1 + math.erf(xs[k] / (vol * math.sqrt(rem)) / math.sqrt(2)))
    else:
        r = random.Random(i * 7919 + 104729)
        fine = []
        for k in range(60):
            x = xs[k]
            fine.append(x)
            for j in range(1, 5):
                left = 5 - (j - 1)                       # seconds from the last point to the next 5 s point
                x = x + (xs[k + 1] - x) / left + vol * math.sqrt((left - 1) / left) * r.gauss(0, 1)
                fine.append(x)
        fine.append(xs[60])

        def prob(t):
            j = min(299, max(0, int(t + 1e-9)))
            rem = max(1.0, 300 - j)
            return 0.5 * (1 + math.erf(fine[j] / (vol * math.sqrt(rem)) / math.sqrt(2)))

    def book(t):
        m = D(str(round(min(.97, max(.03, prob(t))), 2)))
        return {"bid": m - TICK, "ask": m + TICK, "age_s": 0.1}
    book.p = prob
    return book, ("1" if xs[60] > 0 else "0")


def points_to(path) -> str:
    """The outcome a path's own final price points to: UP above 0.50, DOWN below it, else NEITHER."""
    q = path(299.0)
    mid = (D(str(q["bid"])) + D(str(q["ask"]))) / 2
    return "UP" if mid > D("0.5") else "DOWN" if mid < D("0.5") else "NEITHER"


@functools.lru_cache(maxsize=None)
def _arm(cap: int, act: str) -> tuple:
    from scripts import l5_btc5m_arming_package as P
    from tests.test_l5_btc5m_independent import args
    argv = list(args())
    if cap != BASELINE[0]:
        argv += [P.RESEARCH_CAP_OPTION, str(cap)]
    if act != BASELINE[1]:
        argv += [P.RESEARCH_RETAIN_OPTION, act]
    buf = io.StringIO()
    P.set_stage(None)
    try:
        with contextlib.redirect_stdout(buf):
            rc = P.main(argv)
    finally:
        P.set_stage(None)
    doc = json.loads(buf.getvalue())
    fails = [f[-1] for f in doc["validation"]["failures"]]
    if (cap, act) == BASELINE:
        good = rc == 0 and doc["validation"]["ok"] is True
    else:
        # a research variant is NOT an armable package: the tool says so itself, with exactly this one
        # failure, and still prints the settings the offline comparison runs
        good = rc != 0 and len(fails) == 1 and fails[0].endswith(OFFLINE_ONLY)
    if not good:
        raise RuntimeError("package refused for %s/%s: %s" % (cap, act, doc["validation"]))
    return tuple(sorted(doc["arm_set"].items()))


def arm_set(cap: int, act: str) -> Dict[str, str]:
    """The lane's settings for one configuration: the arm set the package tool emits for it and, for a
    research variant, the offline-simulation mark (`IA.offline_marked`) without which the service refuses the
    variant at arming and on every step. With the mark the real transport sends nothing."""
    return IFA.lane_env(IA.offline_marked(dict(_arm(cap, act))))


def one(cap: int, act: str, name: str, path, settle: Optional[str], *, fee: Optional[str] = None,
        fill: str = "THROUGH", grid: int = 5, workdir: Optional[str] = None) -> Dict[str, Any]:
    """One simulated window of one configuration. `settle` "1" (UP wins) / "0" (DOWN wins) is the path's
    modeled outcome, or None for a named path (both payoffs are then reported and `net` is absent)."""
    env = arm_set(cap, act)
    pin = IA.pinned(env)
    lim = dict(IFA._limits(env), pin=pin)                                                  # noqa: SLF001
    wd = workdir or tempfile.mkdtemp(prefix="ia-econ-")
    try:
        model = dict(FILLS[fill] or {})
        if grid != 5:
            model["sub_s"] = STEP_S[grid]
        r = IA.run(env, name, path, workdir=wd, settle=settle or "1",
                   fee=None if fee in FEE_BPS else fee, fee_bps=FEE_BPS.get(fee), model=model or None)
    finally:
        if workdir is None:
            shutil.rmtree(wd, ignore_errors=True)
    out: Dict[str, Any] = {"cap": cap, "act": act, "path": name, "fee": fee or "0", "fill": fill, "grid": grid}
    b = r.get("if") or {}
    if r.get("error") or r.get("preflight") != "PASSED" or "qty" not in b:
        out["error"] = str(r.get("error") or r.get("preflight_failed") or "NO_RESULT")[:160]
        return out
    sends = IA._sends(r)                                                                   # noqa: SLF001
    q, c = b["qty"], b["cost"]
    total = sum(c.values(), ZERO)
    wcs = [l["wc"] for l in b["log"] if l["wc"].get("ok")]
    peak, fall = ZERO, ZERO
    for w in wcs:
        peak = max(peak, w["held_floor"])
        fall = max(fall, peak - w["held_floor"])
    pay = {UP: q[UP] - total, DOWN: q[DOWN] - total}
    fl = r["ia"]["fills"]
    notional = sum((D(f["qty"]) * D(f["price"]) for f in fl), ZERO)
    out.update(
        sends=len(sends), risk_sends=sum(1 for s in sends if s["kind"] in IA.RISK_ADDING),
        dust_sends=sum(1 for s in sends if s["qty"] <= DUST), cancels=b.get("cancels") or 0,
        fills=len(fl), up=str(q[UP]), down=str(q[DOWN]), pairs=str(min(q.values())),
        end_unmatched=str(abs(q[UP] - q[DOWN])),
        cost=str(total), pay_up=str(pay[UP]), pay_down=str(pay[DOWN]),
        #: what the ledger booked above the fills' own notional
        commission=str(total - notional),
        worst_modeled=str(min([w["worst"] for w in wcs] or [ZERO])),
        peak_floor=str(peak), fall_from_peak=str(fall),
        peak_exposure=str(max([w["total"] for w in wcs] or [ZERO])),
        max_one_sided=str(max([w["one_sided_shares"] for w in wcs] or [ZERO])),
        grades=IA.common(r, lim, pin))
    if settle is not None:
        out["settle"] = "UP" if settle == "1" else "DOWN"
        out["net"] = str(pay[UP] if settle == "1" else pay[DOWN])
        if hasattr(path, "p"):
            #: THE MODEL-EXACT EXPECTATION of this window's net (docstring): every contract valued at the
            #: model's probability of its side at the poll it was filled on, less the all-in cost
            fair = sum(float(f["qty"]) * (path.p(f["t"]) if f["side"] == UP else 1 - path.p(f["t"]))
                       for f in fl)
            out["model_expected"] = "%.6f" % (fair - float(total))
    else:
        out["path_points_to"] = points_to(path)
    return out


#: the conditions every configuration is run under on the SEEDED paths: (fee, fill model, grid)
SEEDED_CONDITIONS = ((None, "THROUGH", 5), ("0.002", "THROUGH", 5), ("0.01", "THROUGH", 5),
                     ("bps100", "THROUGH", 5), (None, "TOUCH", 5), (None, "THROUGH", 1))
NAMED_CONDITIONS = ((None, "THROUGH", 5), ("0.002", "THROUGH", 5), ("0.01", "THROUGH", 5),
                    ("bps100", "THROUGH", 5), (None, "TOUCH", 5))


def jobs(paths: int = PATHS, *, named: bool = True) -> List[tuple]:
    """Every run of the full comparison, in a fixed order: (cap, act, kind, path key, fee, fill, grid)."""
    out: List[tuple] = []
    for cap, act in CONFIGS:
        if named:
            for name in NAMED:
                for fee, fill, grid in NAMED_CONDITIONS:
                    out.append((cap, act, "named", name, fee, fill, grid))
        for i in range(paths):
            for fee, fill, grid in SEEDED_CONDITIONS:
                out.append((cap, act, "seeded", i, fee, fill, grid))
    return out


def run_job(job: tuple) -> Dict[str, Any]:
    cap, act, kind, key, fee, fill, grid = job
    try:
        if kind == "named":
            row = one(cap, act, key, NAMED[key][1], None, fee=fee, fill=fill, grid=grid)
            row["shape"] = NAMED[key][0]
        else:
            path, settle = seeded_path(key, grid)
            row = one(cap, act, "path%03d" % key, path, settle, fee=fee, fill=fill, grid=grid)
    except (Exception, SystemExit) as exc:                                                # noqa: BLE001
        row = {"cap": cap, "act": act, "path": str(key), "fee": fee or "0", "fill": fill, "grid": grid,
               "error": "%s: %s" % (type(exc).__name__, str(exc)[:120])}
    row["kind"] = kind
    return row


def _f(x) -> float:
    return float(x)


def breakeven(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Break-even shares of one configuration's SEEDED windows (SIMULATED).

    by outcome      among windows that held inventory: w = mean simulated net of those that settled above 0,
                    l = mean loss of those that settled at or below 0; the share of winning windows at which
                    the two cancel is l / (w + l). `observed` is the share that did settle above 0.
    by worst case   LOCKED windows end with both settlement payoffs >= 0 (completed pairs carry them);
                    g = their mean worst-case payoff. The others end with a negative payoff on at least one
                    side; L = the mean of that negative payoff taken as a loss (the adverse outcome). The
                    share of locked windows at which g and L cancel is L / (g + L). This is the owner's
                    "profit per reversal against loss per one-way market" arithmetic on simulated windows.
    """
    held = [r for r in rows if _f(r["up"]) + _f(r["down"]) > 0]
    out: Dict[str, Any] = {"windows": len(rows), "held": len(held)}
    wins = [_f(r["net"]) for r in held if _f(r["net"]) > 0]
    loss = [-_f(r["net"]) for r in held if _f(r["net"]) <= 0]
    if wins and loss:
        w, l_ = statistics.mean(wins), statistics.mean(loss)
        out.update(mean_win=w, mean_loss=l_, breakeven_win_share=l_ / (w + l_) if w + l_ > 0 else None,
                   observed_win_share=len(wins) / len(held))
    locked = [min(_f(r["pay_up"]), _f(r["pay_down"])) for r in held
              if min(_f(r["pay_up"]), _f(r["pay_down"])) >= 0]
    open_ = [-min(_f(r["pay_up"]), _f(r["pay_down"])) for r in held
             if min(_f(r["pay_up"]), _f(r["pay_down"])) < 0]
    if locked and open_:
        g, big = statistics.mean(locked), statistics.mean(open_)
        out.update(mean_locked_worst_case=g, mean_adverse_loss_not_locked=big,
                   breakeven_locked_share=big / (g + big) if g + big > 0 else None,
                   observed_locked_share=len(locked) / len(held))
    return out


def _se(xs: List[float]) -> float:
    return statistics.stdev(xs) / math.sqrt(len(xs)) if len(xs) > 1 else 0.0


def _drawdown(xs: List[float]) -> float:
    """The largest fall of the running sum of `xs` from its earlier peak (starting at 0)."""
    run = peak = worst = 0.0
    for x in xs:
        run += x
        peak = max(peak, run)
        worst = max(worst, peak - run)
    return worst


def aggregate(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Per configuration and condition (fee, fill model, grid) over the SEEDED windows, with the paired
    difference against the default configuration on the SAME paths, realized and model-expected; and the
    named paths as they are. SIMULATED."""
    good = [r for r in rows if "error" not in r]
    seeded = [r for r in good if r["kind"] == "seeded"]
    by: Dict[tuple, Dict[str, Dict[str, Any]]] = {}
    for r in seeded:
        by.setdefault((r["fee"], r["fill"], r.get("grid", 5), r["cap"], r["act"]), {})[r["path"]] = r
    table = []
    for (fee, fill, grid, cap, act), mine in sorted(by.items(), key=lambda kv: (
            kv[0][2], kv[0][1], kv[0][0], kv[0][3], kv[0][4])):
        base = by.get((fee, fill, grid) + BASELINE, {})
        keys = sorted(mine)
        rs = [mine[p] for p in keys]
        nets = [_f(r["net"]) for r in rs]
        both = [p for p in keys if p in base]
        diff = [_f(mine[p]["net"]) - _f(base[p]["net"]) for p in both]
        has_ev = all("model_expected" in r for r in rs)
        evs = [_f(r["model_expected"]) for r in rs] if has_ev else []
        ediff = ([_f(mine[p]["model_expected"]) - _f(base[p]["model_expected"]) for p in both]
                 if has_ev and all("model_expected" in base[p] for p in both) else [])
        contracts = sum(_f(r["up"]) + _f(r["down"]) for r in rs)
        worst = [min(_f(r["pay_up"]), _f(r["pay_down"])) for r in rs]
        unm = [_f(r.get("end_unmatched", abs(_f(r["up"]) - _f(r["down"])))) for r in rs]
        table.append({
            "fee": fee, "fill": fill, "grid": grid, "cap": cap, "act": act, "n": len(rs),
            #: REALIZED on the modeled settlements (carries settlement noise)
            "mean_net": statistics.mean(nets), "se_net": _se(nets), "median_net": statistics.median(nets),
            "worst_net": min(nets), "best_net": max(nets), "sum_net": sum(nets),
            "share_net_positive": sum(1 for x in nets if x > 0) / len(rs),
            "windows_losing_005": sum(1 for x in nets if x <= -0.05),
            #: MODEL-EXPECTED (no settlement noise): the fill edge less commissions
            "mean_model_expected": statistics.mean(evs) if evs else None,
            "se_model_expected": _se(evs) if evs else None,
            "model_expected_per_contract": (sum(evs) / contracts) if evs and contracts else None,
            "luck_realized_minus_expected": (statistics.mean(nets) - statistics.mean(evs)) if evs else None,
            "contracts_per_window": contracts / len(rs),
            "mean_up": statistics.mean(_f(r["up"]) for r in rs),
            "mean_down": statistics.mean(_f(r["down"]) for r in rs),
            "mean_pairs": statistics.mean(_f(r["pairs"]) for r in rs),
            #: over ALL windows: both settlement payoffs above 0 (profitable under either outcome), and
            #: both at or above 0 (a window with no inventory counts here and not above)
            "share_profitable_either_outcome": sum(1 for x in worst if x > 0) / len(rs),
            "share_no_loss_either_outcome": sum(1 for x in worst if x >= 0) / len(rs),
            "mean_end_unmatched": statistics.mean(unm), "max_end_unmatched": max(unm),
            "mean_sends": statistics.mean(r["sends"] for r in rs),
            "max_sends": max(r["sends"] for r in rs),
            "max_risk_sends": max(r.get("risk_sends", 0) for r in rs),
            "mean_dust_sends": statistics.mean(r["dust_sends"] for r in rs),
            "mean_cancels": statistics.mean(r["cancels"] for r in rs),
            "worst_modeled_downside": min(_f(r["worst_modeled"]) for r in rs),
            #: within a window: the largest fall of the held worst case from its earlier peak (the peak
            #: starts at 0, so a fall from a POSITIVE locked floor can exceed the absolute downside limit
            #: while the worst case itself stays inside it)
            "max_fall_of_worst_case_from_peak": max(_f(r.get("fall_from_peak", 0)) for r in rs),
            #: across the windows in path order: the largest fall of the cumulative realized net
            "max_drawdown_cumulative_net": _drawdown(nets),
            "peak_exposure": max(_f(r["peak_exposure"]) for r in rs),
            "giveback_windows": sum(1 for r in rs if _f(r["peak_floor"]) > 0
                                    and min(_f(r["pay_up"]), _f(r["pay_down"])) < 0),
            "graded_bad": sum(1 for r in rs if r["grades"]),
            "vs_default_mean": statistics.mean(diff) if diff else None,
            "vs_default_se": _se(diff) if diff else None,
            "vs_default_better": sum(1 for d in diff if d > 1e-12),
            "vs_default_worse": sum(1 for d in diff if d < -1e-12),
            "vs_default_expected_mean": statistics.mean(ediff) if ediff else None,
            "vs_default_expected_se": _se(ediff) if ediff else None,
            "breakeven": breakeven(rs)})
    return {"label": LABEL, "seeded": table,
            "named": [r for r in good if r["kind"] == "named"],
            "errors": [r for r in rows if "error" in r],
            "fee_labels": {k or "0": v for k, v in FEE_LABEL.items()},
            "fill_models": {k: (v or "through-only") for k, v in FILLS.items()},
            "grids": {str(k): "fill rule applied every %s s" % v for k, v in STEP_S.items()},
            "path_model": seeded_path.__doc__,
            "reading_rule": "The seeded ranking is a contract-count ranking by construction and is not "
                            "evidence on profitability. The two payoffs of a named path must not be averaged."}


def main(argv: Optional[List[str]] = None) -> int:
    """Run the comparison and write one JSON file (rows and aggregates, every figure SIMULATED)."""
    import argparse
    import multiprocessing
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True, help="result file (kept under 2 MB)")
    ap.add_argument("--paths", type=int, default=PATHS, help="seeded paths (default %d)" % PATHS)
    ap.add_argument("--procs", type=int, default=4)
    ap.add_argument("--no-named", action="store_true")
    a = ap.parse_args(argv)
    todo = jobs(a.paths, named=not a.no_named)
    with multiprocessing.Pool(a.procs) as pool:
        rows = pool.map(run_job, todo, chunksize=8)
    agg = aggregate(rows)
    keep = ("cap", "act", "path", "fee", "fill", "grid", "sends", "risk_sends", "dust_sends", "cancels",
            "fills", "up", "down", "cost", "pay_up", "pay_down", "settle", "model_expected",
            "worst_modeled", "peak_floor", "fall_from_peak", "peak_exposure", "error")
    doc = {"label": LABEL, "module": __name__, "runs": len(rows), "paths": a.paths,
           "columns": list(keep),
           #: per-window rows of the fee-0 conditions only (the file stays small); every condition is in
           #: the aggregate
           "rows": [[r.get(k) for k in keep] for r in rows if r["kind"] == "seeded" and r["fee"] == "0"],
           "aggregate": agg}
    with open(a.out, "w") as fh:
        json.dump(doc, fh, separators=(",", ":"), default=str)
    print(json.dumps({"label": LABEL, "runs": len(rows), "errors": len(agg["errors"]),
                      "graded_bad": sum(1 for r in rows if r.get("grades")), "out": a.out}))
    return 0 if not agg["errors"] else 1
