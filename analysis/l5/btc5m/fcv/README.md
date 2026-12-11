# Fill-conditioned valuation (FCV) for Win-Win accumulation admission — offline evidence (MODELED)

Flag: `L5_BTC5M_WINWIN_FCV=ON` (with `L5_BTC5M_WINWIN_DECIDE=ON`); params `L5_BTC5M_WINWIN_FCV_PARAMS`.
Code: `src/l5_btc5m_fcv.py`; hook `fair_fn` in `src/l5_winwin_decide.decide` (default None = unchanged).
Unset: byte-identical (harness `wwtrace_bi/test_byteid.py`, trace fields not stripped). With `w=0,k=0,r0=0.02` and
the flag ON: decisions byte-identical to today (the shrinkage prior).

    fair_s = clamp(w*mid_s + (1-w)*p_s - r0 - k*max(0, mid_s - px) - kt*late, 0.01, 0.99)
    defaults w=0.35 k=0.4 r0=0.02 kt=0  (completions: never valued, passthrough unchanged)

All numbers below are MODELED offline replay (book-touch fill proxy, settle at known outcome). Offline replay has
NOT shown parity with live execution. Not realized P&L. Re-run with new dumps as extra file arguments:

    python3 -I analysis/l5/btc5m/fcv/evaluate.py <repo> [--grid] [--strict] <dumps...>

Corpus 2026-12-11: 2174 steps, 208 markets, 224 accumulation proposal steps = 179 distinct intents, 12 windows with
both an intent and an outcome (3 venue-settled, 9 book-inferred). Per-window $ are small because recorded add qty
is small; read them as relative.

| policy | intents | filled | per-window mean (90% CI) | worst window | worst 20% | filled directional $/ct |
|---|---|---|---|---|---|---|
| A current (p_up -/+ .02) | 33 | 22 | +0.002 (-0.012, +0.019) | -0.038 | -0.031 | +0.022 (n=19) |
| F FCV defaults | 24 | 17 | +0.005 (-0.007, +0.022) | -0.028 | -0.022 | +0.082 (n=14) |
| ALL proposals | 179 | 104 | +0.009 (-0.009, +0.032) | -0.041 | -0.035 | +0.053 (n=81) |
| F - A paired | | | **+0.004 (+0.001, +0.006)**; F>A 6 windows, F<A 0 | | | |
| R random thinning ct-matched to F | | | median +0.002 (+-), F at 83rd pct | | | |

Strict (trade-through) fill proxy: same F - A sign; F at 87th percentile of random thinning.

Reading: F is a better *filter* than today (drops the adds today admits on stale/high p_up, keeps fill-conditioned
value higher, lighter tail), but it is NOT distinguishable from risk-matched random thinning on 12 windows, and the
grid is flat (in-sample; `w=1` admits everything: higher mean, worse tail). Defaults sit inside a neighbourhood where
every F - A is >= 0. Shrinkage: defaults are ~1/3 of the way from today's prior (w=k=0) toward the grid's
mid-weighted region, because the evidence covers only 12 windows.

Not implemented (evidence does not support them yet):
* (B) post-fill same-side reservation: directional matured markouts 10/30/60 s all have 95% CIs spanning 0 (n<=36);
  it would also need new executor state.
* (C) completion pricing: completion settled +0.140+-0.240/ct (n=8); `src/l5_btc5m_adaptive_completion.py` already
  covers completion vs hold; nothing here changes completions.
