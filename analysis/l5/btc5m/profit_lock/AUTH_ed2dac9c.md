# Live authorization package: A/B/C 24-window campaign on ed2dac9c (NOT AUTHORIZED, NOT APPLIED)

* Release: `ed2dac9cb2089ea746dcf189cc67d3757936d2e0` (owner-approved release, 2026-12-12; not arming).
* Parameters, variables, limits, arms and parity: `CAMPAIGN_531a4aad.md` §1–§7, unchanged.
* Dry run on ed2dac9c (2026-12-12 ~15:05Z): T0 2026-12-12T16:30:00Z, hard expiry 18:30:00Z, `validation ok, failures []`. Nonces are regenerated at authorization; this dry-run document is never used.

## Gates that must all hold before arming (fail closed)
1. Publisher snapshot status **RECONCILED** (no reasons, reserve 0, no alerts) on the deployed publisher SHA.
2. Watchdog sweep clean (halt null, open_orders 0, registries OK); `L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC` = hard expiry.
3. Lane deployed alone at ed2dac9c, ceiling 100 on lane and publisher, boot `L5_BTC5M_EFFECTIVE_CONFIG` matches §3, preflight PASSED, starts disarmed.
4. Generator run fresh at authorization time with the publisher's current `day_realized`.
5. Owner's own words naming: ed2dac9c, T0, hard expiry, and "arm".

## Timeline (earliest feasible)
| step | duration | earliest |
|---|---|---|
| walk ends, package presented | — | ~15:30Z |
| owner approves recon lists + goodwill + publisher deploy | owner | ~15:35Z |
| set publisher vars (skipDeploys), redeploy publisher alone, boot + journal pass + snapshot | ~5 min | ~15:42Z |
| verify RECONCILED (or report residual) | ~3 min | ~15:45Z |
| owner live authorization naming T0 | owner | ~15:50Z |
| generator, lane vars, watchdog expiry, lane redeploy alone, preflight | ~10 min | ~16:05Z |
| T0 (generator: T0 ≥ authorization + 30 min) | | **16:20Z–16:30Z** |

15:45Z–17:45Z is not feasible: the generator refuses a T0 under 30 minutes after authorization, and RECONCILED cannot be shown before ~15:45Z.
