# DISARMED DEPLOYMENT PACKAGE — BTC5m latency instrumentation only — **NOT AUTHORIZED**

Prepared 2026-12-06. Nothing here was applied: no Railway access, no variable, no deployment, no release-branch
change, no PR. Applying it needs the owner's explicit approval.

## What it is

* Code: branch `l5-btc5m-latency` (worktree commits `dd840d06c..1436f16ac`, `l5_btc5m_latency.bundle` /
  `.patch` here). All five latency flags are default-off; with every flag unset the executor is byte-identical to
  dd840d06c (8,250-step parity, `lat_parity_out.txt`) and the full suite's failing IDs equal base's.
* Proposed change: ONE variable on the BTC5m live lane, **`L5_BTC5M_LATENCY_LOG=YES`**. It adds a `latency` object
  to each `L5_BTC5M_STEP` line and one `L5_BTC5M_LATENCY_WINDOW` line per window (marks, per-request class counts /
  waits / RTTs, limiter tokens, account reads vs reuses, venue create/insert/fill timestamps by order).
* NOT included: `L5_BTC5M_WS_WAKE`, `L5_BTC5M_PRIVATE_WS`, `L5_BTC5M_ACCOUNT_REUSE`, `L5_BTC5M_CONCURRENT_LEGS`
  (each changes timing or request pattern; each needs its own approval after the instrumentation has measured the
  live baseline).

## Why first

It makes no venue request and takes no decision (observer only: same transport calls, same decisions — parity
`tip_hooks` = base), and it replaces the reconstruction-from-logs estimates of the latency audit with direct
measurements (limiter waits per request class, decision → venue per order, fill seen vs venue fill). Those are
the numbers the simulated "after" profile could not measure.

## Steps (for the owner / coordinator; NOT done)

1. Build the l5-btc5m-live image from a release commit that contains `1436f16ac` (Dockerfile already copies
   `src/l5_btc5m_latency.py` and `src/pmus_private_ws.py`). Run `pytest tests/test_l5_btc5m_*.py` on it.
2. Outside an armed campaign window, set `L5_BTC5M_LATENCY_LOG=YES`; confirm `EFFECTIVE_CONFIG.latency_flags`
   shows `{"L5_BTC5M_LATENCY_LOG": "YES"}` only.
3. Check one window: `L5_BTC5M_STEP.latency.v == 1`, request counts match the limiter's own counters.
4. Rollback: unset the variable (no state to clean up).

Risk bounds, pending-order reservations, account-wide exposure limits, exact-order reconciliation, the watchdog and
fail-closed behaviour are unchanged by this flag.
