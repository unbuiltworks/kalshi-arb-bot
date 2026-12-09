# BTC5m execution attribution + maker hybrid on identical windows (2026-12-09, OFFLINE)

Directive #251 comment 7537638364. Pre-registration 83a2ba50e (committed before results).
Script `attrib.py`, aggregates `result.json`. Inputs: exp40 rows (analyzer e0f8d6b1; 157 rows,
67 venue-confirmed fills, 36 windows, campaigns C1630/C1845/C2105 on 2026-12-08), read-only
recorder PMUS_LADDER_ROWS/PMUS_TRADE_ROWS logs for the same windows. Nothing traded, deployed or armed.
Markouts are diagnostics only; settled value minus price is the outcome. Fees: venue maker 0.
Rewards credited: $0. Per-share values; CI95 = window-cluster bootstrap.

## Roles
OPEN 36, EXTEND **0** (the exp40 lane never adds same side; EXTEND is unmeasurable here), COMPLETE 31
(one lane "OPENING" fill was economically a COMPLETE).

## Markouts (side mid at fill+h minus fill price; censored at expiry)
| role | 1 s | 5 s | 15 s | 30 s | settlement |
|---|---|---|---|---|---|
| OPEN (36) | +0.000 [-0.007,+0.006] | -0.004 [-0.021,+0.011] | +0.005 [-0.023,+0.036] | -0.028 [-0.072,+0.017] | **-0.166 [-0.299,-0.020]** |
| COMPLETE (31) | +0.012 [-0.001,+0.026] | -0.004 [-0.030,+0.020] | +0.005 [-0.028,+0.037] | +0.059 [+0.004,+0.109] | **+0.181 [+0.021,+0.337]** |
| ALL (67) | +0.006 | -0.004 | +0.005 | +0.013 | -0.006 [-0.033,+0.015] |

Conditional (median splits, settlement): OPEN pre-placement 5 s side-mid move >= +1c -0.290
[-0.436,-0.102] vs < +1c -0.028; OPEN with fv-mid <= -0.1c -0.256 vs above -0.076; OPEN time-left
high (early) -0.279 vs -0.053; queue-ahead high -0.223 vs -0.111; depth no difference.
Spread was 1c on every fill (no variation). BTC move in the 1 s after placement (POST, diagnostic,
not usable as a filter): down -0.367 vs up +0.013. COMPLETE: no pre-decision split excludes 0
except depth-high +0.30 and time-left-high (early) +0.38.

## Attribution (per share, 67 fills; identity value - px - fee = edge + rest + post)
| component | mean [CI95] |
|---|---|
| quoted edge (mid at decision - px) | +0.031 [+0.024,+0.039] |
| stale quote / rest drift (mid at fill - mid at decision) | -0.010 [-0.018,-0.003] (COMPLETE -0.020, OPEN -0.002) |
| post-fill (value - mid at fill) | -0.026 [-0.054,-0.006] |
|  - queue selection (filled post - unfilled comparable post) | **-0.164 [-0.261,-0.059]** |
|  - fair-value error (unfilled comparables' value - mid, n=46) | +0.138 [+0.030,+0.219] (noise of 20 windows; not an edge) |
| fees | 0 |
| **settled value - px** | **-0.006 [-0.033,+0.015]** |
Filled vs unfilled at placement (no lookahead): fills had negative L1 imbalance (-0.09 vs +0.08)
and negative 5 s flow (-89 vs +143), dist 2 vs 3 ticks. Unfilled counterfactual +0.221 [+0.026,+0.394],
shadow other side +0.117: the quotes that fill are the ones the market is leaving (adverse selection).

## Live actual on the 36 windows
Settled arithmetic on confirmed fills: **-$0.0183 total**, -$0.0005/window [-0.0040,+0.0025];
per-share equivalent -0.011 [-0.057,+0.029].

## Maker hybrid (repro.py 4dfeecff `sim`, unchanged) on the identical 36 windows, q=1, $/window
Quote-grid models, zero latency: MAKER_HYBRID STRICT -0.013 [-0.040,+0.006], TOUCH -0.013, OPT -0.007;
LIVE_SIM_APPROX -0.044 / -0.042 / +0.004; STRADDLE -0.227 / -0.203 / -0.101.
Print-based fills (recorder prints; validated on live orders: TOUCH recall 47/67, false fill 4/22;
STRICT 33/67, 2/22, i.e. both under-fill, trade rows are truncated), measured latency ack 0.45 s / cancel 0.13 s:
| arm | STRICT_PRINT | TOUCH_PRINT | OPT_PRINT | fills |
|---|---|---|---|---|
| MAKER_HYBRID | +0.001 [-0.020,+0.017] | +0.006 [-0.018,+0.025] | +0.004 [-0.019,+0.022] | 0.4 |
| TAKER_HYBRID | +0.004 [-0.018,+0.021] | +0.007 [-0.016,+0.024] | +0.005 | 0.5 |
| LIVE_SIM_APPROX | +0.018 [-0.013,+0.036] | +0.015 [-0.016,+0.033] | +0.015 | 2.0 |
| STRADDLE | -0.070 [-0.127,-0.018] | -0.017 | -0.013 | 12 |
At 2x latency MAKER_HYBRID +0.001/+0.006, LIVE_SIM_APPROX -0.022/-0.011. Zero-latency print
LIVE_SIM_APPROX +0.030 is not credible against the live -0.011 per share (parity fails).

## Decision (pre-registered): NO-GO, no code fix
No arm has lower CI95 > 0 under STRICT_PRINT and TOUCH_PRINT. Queue selection (adverse selection
on OPEN) is the significant loss component and wipes out the quoted edge; stale-rest drift is small
but significant on COMPLETE. The only pre-decision candidate filter (skip OPEN after a >= +1c 5 s
side-mid rise) fails out-of-sample (first half -0.140 vs -0.164, second +0.098 vs -0.405) and is an
opening-selection filter of the kind already rejected; so no fix is made and no suite run was needed.
EXTEND cannot be evaluated (0 fills). Maker-first remains an unproven hypothesis.
