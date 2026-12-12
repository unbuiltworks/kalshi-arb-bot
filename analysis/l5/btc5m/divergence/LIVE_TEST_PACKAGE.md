# Proposed maker-only live A/B probe: L5_BTC5M_WINWIN_SEED (DOC ONLY, NOT APPROVED, NOT APPLIED)

This document is a proposal for the owner to approve or reject. It authorizes nothing. Only the owner's own
words, naming the exact SHA, T0, hard expiry and the configuration below, can authorize a run. Every existing
cap, preflight, the watchdog, reconciliation and the stops stay as they are. No limit is raised.

## Purpose

Measure on our own account what the offline simulation cannot:

* the seed fill rate on PMUS;
* adverse selection on the seed lots;
* how often a positive floor is established;
* the protected-floor behaviour.

Settlement must be venue-confirmed. This is a measurement probe, not a profitability test. The offline
expected value is negative (`RESULT.md` section 0).

## Release

* **Implementation SHA:** `749f362f0c4538f841f089d2139f879c92ec8619`, branch `dev/l5-btc5m-divergence-accum`.
  It is based on 531a4aad. Later commits on the branch touch only `analysis/`.
* **Deploy rule:** deploy exactly this SHA, or a later SHA only if the owner names it.
* **Release precondition:** the full-suite regression must show 0 new failures against the 43-id baseline
  (`REGRESSION.md`).

## Configuration (lane `l5-btc5m-live`)

* **Mode:**
  * `L5_BTC5M_WINWIN_SEED=ON` on the A/B arm windows only, for example by a separate owner-approved rotation.
    Until such a rotation exists, run all windows of a short campaign.
  * `L5_BTC5M_WINWIN_SEED_PARAMS={"mode":"PCT","retain_frac":0.5,"seed_qty":0.17,"seed_offset_ticks":6,"seed_max_pair":0.98,"seed_until_s":90,"seed_downside_usd":0.20,"swing":0.20,"add_qty":0.17,"last_add_s":285,"maker_fee_per_share":0}`
* **Unset or OFF:** `L5_BTC5M_PROFIT_ACCUM` OFF, `L5_BTC5M_PROFIT_ABC` unset and
  `L5_BTC5M_TAKER_COMPLETION=NO`. The mode suppresses core PLACEs, but the profit-accum step would still run
  on its own.
* **Caps:** unchanged from the last approved package:
  * exposure 2.00;
  * unmatched 0.40;
  * window loss 0.50;
  * daily loss 5.00;
  * campaign loss 2.00;
  * stop after 3 consecutive losses;
  * stop-loss per window 0.15.
* **Fit within the caps:** the seed downside of 0.20 and adds of 0.17 shares fit inside them. The executor's
  `_place` checks bind regardless.
* **Window count:** 24 windows, maker-only, one market, one outstanding order. There is no automatic repeat
  or relaunch.

## Preconditions (all must hold; fail closed)

1. **Headroom.** Fresh, RECONCILED publisher headroom H ≥ 2.50 + other-lane exposure + reservations, under
   the same rule as `../profit_lock/PACKAGE_FULL.md` §1. The last reading was −9.18, so this is a
   **blocker**.
2. **Reconciliation.** Durable reconciliation of every prior campaign is complete. There are no UNCERTAIN
   orders and no unsettled own windows.
3. **Preflight.** A fresh `l5_btc5m_campaign_preflight` and watchdog hard expiry, run on the release SHA.
4. **Arming document.** The arming package generator (`scripts/l5_btc5m_arming_package.py`) has no flag for
   this mode yet. Either it is extended (a separate change, offline-reviewed), or the two variables are set
   by the owner beside the generator output. The variable list must be compared by name in the dashboard;
   Claude never reads values.
5. **Owner approval** in the owner's own words for this SHA, T0 and configuration.

## Measures (report separately, with venue-confirmed figures distinguished from simulated ones)

* the seed leg fill rate, with both legs, one leg and none reported separately;
* the opening pair cost;
* whether a positive floor was established, and the floor at expiry;
* add fills and cycles;
* missed fills;
* adverse selection on seed lots (unconditional value per share);
* unmatched losses;
* fees;
* settled P&L split into matched and residual;
* verified incentives, kept separate;
* every losing window.

## Remaining blockers and earliest start

* **Blockers:**
  * headroom (precondition 1);
  * reconciliation of the current campaign;
  * the arming-generator gap (precondition 4);
  * owner approval.
* **Code:** done at the SHA above, with tests; the full-suite comparison is in `REGRESSION.md`.
* **Earliest feasible start:** the first T0 after headroom is restored and reconciliation is clean, followed by
  a fresh preflight and approval. No date can be given while H is below 2.50.
