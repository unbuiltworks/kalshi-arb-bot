# Reference campaign on 0973c6bc versus the C104 release

Read-only comparison. Nothing was deployed, armed or changed; no limit is proposed to change.
Labels are strict: **LIVE SETTLED** = settlement arithmetic on venue-confirmed fills of our own account;
**SIMULATED / MODELED** = replay or estimate, no live parity; **INFERRED** = derived by me from another figure.

- Reference release: `0973c6bc0f85f7ff32773533e3860802cb705665` (committed 2026-12-14 04:30:06Z).
- C104 release: `a6ab58251585c57347afdc7c2eff9a2406967d6c` (2026-12-15 21:56:20Z). `0973c6bc` is an ancestor;
  57 commits lie between them, 30 non-merge commits touch `src/`.

## Summary

1. The reference is real and is campaign `btc5m-ab-20261214-0525z` (05:25-07:25Z, 24 windows). **LIVE SETTLED
   net +$0.9652**; 22 of 24 windows had a positive worst-case payoff (profit under either outcome) and a positive
   settled net. Cash redemption was not evidenced, so it is settled, not proven cash-realized.
2. The reference did **not** run the controller C104 runs. It ran the Win-Win seed controller (two-sided maker
   opening, small maker adds, maker-only completion). C104 runs the maker-hybrid CYCLE controller plus the
   inventory planner. `L5_BTC5M_MAKER_HYBRID=YES` replaces the reference controller's proposals outright.
3. The reference controller is still in the C104 release, unchanged in its rules. Everything added since is
   behind switches. The reference behaviour is recoverable as a **configuration of `a6ab5825`**: leave
   `L5_BTC5M_MAKER_HYBRID` unset and keep the execution and accounting switches on. No code change.
4. The hybrid differs from the reference in five ways that the record ties to results: the 0.40-0.60 opening band,
   a 2-tick instead of 5-tick opening distance, taker recovery instead of maker completion, 0.50-share cycle legs
   instead of about 0.12-share adds, and (C104) no repeat pairs at all.
5. Caution: the reference is one night, n=24, tiny size. It is the behavioural baseline for execution, not proof
   of profitability. The same record shows the A/B difference inside it is not distinguishable from noise.

## 1. What the record confirms

| item | finding | source | status |
|---|---|---|---|
| campaign id, time | `btc5m-ab-20261214-0525z`, T0 05:25Z, hard expiry 07:25Z, 24 windows | package `go20` (generator output; release pin = 0973c6bc) | confirmed |
| design | alternating A/B: even windows arm A (existing "Arm D" opening), odd windows arm B (pre-open arming + simultaneous two-leg open) | package feature file; owner direction in issue #251 comment of 2026-12-14 03:52Z | confirmed |
| net result | +$0.9652 (matched +1.8754 = initial pair +1.3350 and later matched +0.5404; residual -0.9102; fees 0; rewards/rebates 0) | reconciliation report and its per-window table; I re-summed the table: +0.9652 | **LIVE SETTLED** |
| settlement | 23 windows seen settled by the lane; the 24th (0720z) confirmed by the public recorder; 24/24 outcomes agree | execution review, section 0 | confirmed |
| venue account number | lane P&L moved +$0.8053 over the windows that had settled by then, against +$0.8095 reconstructed (gap -$0.0042) | execution review, section 0 | confirmed for $0.81 of the $0.97 |
| 22 of 24 net positive | yes; the two losers are 0610z (-0.22) and 0710z (-0.265), both arm B, both one-sided openings | per-window table | **LIVE SETTLED** |
| 22 of 24 profitable under either outcome | yes: min(UP qty, DOWN qty) - cost > 0 in the same 22 windows | **INFERRED** by me from the settled quantities and costs | confirmed arithmetically |
| per arm | A +0.7653 (12/12 positive, 12/12 two-sided); B +0.1999 (10/12) | reconciliation report | **LIVE SETTLED** |

Not confirmed:

- **Issue #251 does not record it.** All 753 comments (through 2026-12-15 20:52Z) were read. None names
  `0973c6bc`, the campaign id or 0.9652. `L5_STATUS.md` and `APPROVAL_QUEUE.md` on
  `dev/l5-recorder-depth-trades` do not either. The figures exist only in two uncommitted session reports
  (reconciliation and execution review) built from lane logs. I did not re-derive them from raw logs.
- **Cash.** No redemption-credit or balance line was found. $0.1557 (three windows) has no account line after
  settlement in the logs.
- **The approval and arming record** of this campaign was not found in issue #251.
- **Repeatability.** A second package on the same release (arm A only, 14:00Z) was drafted and never approved or
  run. No other campaign ran this exact release.

Per-window LIVE SETTLED results (USD; "floor" = min(UP, DOWN) - cost, the payoff under the worse outcome):

| window | arm | UP qty | DOWN qty | cost | net | floor | open pair cost | first submit s | second side filled s |
|---|---|---|---|---|---|---|---|---|---|
| 0525z | A | 0.62 | 0.50 | 0.4728 | +0.0272 | +0.0272 | 0.90 | 9.4 | 43.9 |
| 0530z | B | 0.62 | 0.50 | 0.4648 | +0.0352 | +0.0352 | 0.86 | 14.8 | 84.0 |
| 0535z | A | 0.62 | 0.99 | 0.5860 | +0.0340 | +0.0340 | 0.91 | 6.6 | 69.8 |
| 0540z | B | 0.74 | 0.62 | 0.5894 | +0.0306 | +0.0306 | 0.91 | 43.9 | 147.9 |
| 0545z | A | 0.74 | 0.74 | 0.6204 | +0.1196 | +0.1196 | 0.90 | 8.8 | 28.1 |
| 0550z | B | 1.10 | 0.98 | 0.8818 | +0.0982 | +0.0982 | 0.89 | 18.8 | 29.4 |
| 0555z | A | 0.50 | 0.50 | 0.4500 | +0.0500 | +0.0500 | 0.90 | 6.6 | 19.2 |
| 0600z | B | 1.00 | 1.00 | 0.8550 | +0.1450 | +0.1450 | 0.81 | 18.2 | 54.7 |
| 0605z | A | 0.50 | 0.50 | 0.4450 | +0.0550 | +0.0550 | 0.89 | 20.5 | 56.0 |
| 0610z | B | 0.00 | 0.50 | 0.2200 | -0.2200 | -0.2200 | none | 19.7 | never |
| 0615z | A | 0.50 | 0.50 | 0.4250 | +0.0750 | +0.0750 | 0.85 | 6.6 | 59.7 |
| 0620z | B | 0.86 | 0.86 | 0.6994 | +0.1606 | +0.1606 | 0.77 | 19.3 | 121.2 |
| 0625z | A | 0.50 | 0.50 | 0.4600 | +0.0400 | +0.0400 | 0.92 | 25.9 | 101.6 |
| 0630z | B | 0.50 | 1.37 | 0.4719 | +0.0281 | +0.0281 | 0.89 | 19.3 | 21.6 |
| 0635z | A | 0.50 | 0.50 | 0.4500 | +0.0500 | +0.0500 | 0.90 | 6.6 | 92.8 |
| 0640z | B | 0.50 | 0.50 | 0.4450 | +0.0550 | +0.0550 | 0.89 | 13.5 | 40.9 |
| 0645z | A | 0.62 | 0.62 | 0.5040 | +0.1160 | +0.1160 | 0.90 | 9.8 | 26.6 |
| 0650z | B | 0.50 | 0.62 | 0.4728 | +0.0272 | +0.0272 | 0.90 | 17.6 | 31.2 |
| 0655z | A | 0.50 | 0.50 | 0.4500 | +0.0500 | +0.0500 | 0.90 | 6.6 | 62.8 |
| 0700z | B | 0.25 | 0.25 | 0.2450 | +0.0050 | +0.0050 | 0.98 | 19.0 | 219.9 |
| 0705z | A | 0.50 | 0.50 | 0.3800 | +0.1200 | +0.1200 | 0.76 | 11.2 | 82.3 |
| 0710z | B | 0.50 | 0.00 | 0.2650 | -0.2650 | -0.2650 | none | 25.1 | never |
| 0715z | A | 0.87 | 0.50 | 0.4715 | +0.0285 | +0.0285 | 0.89 | 6.6 | 29.2 |
| 0720z | B | 0.50 | 0.50 | 0.4000 | +0.1000 | +0.1000 | 0.80 | 33.8 | 96.7 |

Residual inventory lost in all 10 windows that had one (-0.9102); the matched pairs carried the result.

## 2. Configuration: reference package versus C104 package

Only non-secret configuration keys were read. Approval documents, allowlists, session and identity values were
not printed or copied.

**Identical in both** (18 keys): `L5_BTC5M_CONTROLLER=ON`, `L5_BTC5M_CAMPAIGN=ON`, `L5_BTC5M_ACCUMULATION=ALL`,
`L5_BTC5M_WINWIN_SEED=ON`, `L5_BTC5M_WINWIN_SEED_PARAMS={"phased":2,"two_sided_open":true}`,
`L5_BTC5M_C6_INTEGRATED=ON` (`rest_scoring ON`), `L5_BTC5M_DYNAMIC_ACCUM=ON`, `L5_BTC5M_ADAPTIVE_COMPLETION=ON`,
`L5_BTC5M_AC_LOSS_BUDGET_USD=0.05`, `L5_BTC5M_DYNAMIC_SIZING=OFF`, `L5_BTC5M_TAKER_COMPLETION=NO`,
`L5_BTC5M_OPEN_FASTMOVE_FILTER=OFF`, `L5_BTC5M_WINWIN_ATOMIC_SET=OFF`, `L5_BTC5M_WINWIN_COMPLETION_REPRICE=OFF`,
`L5_BTC5M_WINWIN_POSTPAIR_SIZING=LADDER`, `L5_WINDOW_BUDGET_EXACT=ON`, `L5_LIVE_AUTH_MAX_WINDOWS=24`, and the
dollar limits: per side 1.20, unmatched 0.40, window loss 0.50.

**Limits file:** identical except that the reference carries `taker_allowed: false` and C104 does not (C104 has
the approved taker terms). The dollar limits are byte-identical. C104 also carries the size-alternation arm
limits `L5_BTC5M_SIZE_S1_LIMITS` (unmatched 0.80, window loss 0.80 on the 1.0-share arm); the reference had no
size alternation.

**Only in C104** (absent in the reference, so default OFF there):

| key | C104 value | group |
|---|---|---|
| `L5_BTC5M_MAKER_HYBRID` | YES | controller selection |
| `L5_BTC5M_MAKER_HYBRID_PARAMS` | CYCLE, `ld_max_adds` 1, `ld_dynamic` true, `pair_ceiling` 0.96, `completion_ceiling` 0.98, `rung_margins` 0.04/0.06/0.12 | hybrid parameters |
| `L5_BTC5M_MH_OPEN_STATES` | ON | hybrid opening state machine |
| `L5_BTC5M_MH_OPEN_REF_BID`, `L5_BTC5M_MH_INIT_PAIR_PREVALIDATE`, `L5_BTC5M_MH_INIT_PARTIAL_RECOVERY` | ON | hybrid execution |
| `L5_BTC5M_MAKER_OPEN_TAKER_FALLBACK`, `L5_BTC5M_MAKER_CYCLE_TAKER_FALLBACK` | YES | taker |
| `L5_BTC5M_CYCLE_PROFIT_GUARD` (+`_MODE` LATE, `_LATE_S` 150) | ON | hybrid guard |
| `L5_BTC5M_WW_INVENTORY`, `L5_BTC5M_WW_INVENTORY_PARAMS` | ON, risk budget 0.05 | planner |
| `L5_BTC5M_EXTEND_PROFIT_GUARD`, `L5_BTC5M_COMPLETION_BUDGET_PRIORITY`, `L5_BTC5M_RESV_PRECHECK_BEFORE_CLAIM` | ON | guard / reservation |
| `L5_BTC5M_OPEN_PAIR_OR_SKIP`, `L5_BTC5M_OPEN_PAIR_PREVALIDATE`, `L5_BTC5M_OPEN_SIBLING_RESYNC` | ON | opening execution |
| `L5_BTC5M_PRESEND_BOOK_REFRESH`, `L5_BTC5M_PRESEND_TOUCH_TOL_TICKS` | ON, "1,2" | stale-quote guard |
| `L5_BTC5M_WW_OPEN_SYNC`, `L5_BTC5M_WW_STALE_LEG_TICKS`, `L5_BTC5M_WW_COMPLETION_CONTINUOUS` | ON, 3, ON | reference-controller corrections |
| `L5_BTC5M_STALE_REFUSAL_RECOMPUTE`, `L5_BTC5M_PREDECISION_ACCOUNT_READ`, `L5_BTC5M_FAST_TAIL`, `L5_BTC5M_NEXT_WINDOW_PREP`, `L5_BTC5M_LATENCY_MEASURE` | ON | timing / instrumentation |
| `L5_BTC5M_SIZE_ALTERNATE`, `L5_BTC5M_SIZE_AB_QTYS`, `L5_BTC5M_SIZE_S1_LIMITS` | ON, 0.5/1.0 | size arm |
| `L5_ALLOWLIST_OWN_PENDING_LAG_TOLERANT`, `L5_ALLOWLIST_OWN_SETTLED_LAG_TOLERANT`, `L5_BTC5M_CAMPAIGN_RECON_ACCEPT_BOUND`, `L5_BTC5M_RESIDENT_WHEN_DISARMED` | set | accounting / operations |

**Only in the reference:** `L5_BTC5M_AB_ALTERNATE=ON` (the A/B alternation; empty in C104, which means arm A
opening code in every window).

## 3. Code changes 0973c6bc..a6ab5825 in `src/`, by behaviour

The 30 commits state default OFF, and several ship parity tests against their parent. I did not re-run those
parity tests for this report. "Active" refers to the C104 configuration.

| change (commit) | class | switch | active in C104 | applies to reference controller |
|---|---|---|---|---|
| Stale-quote check before POST, with 1/2-tick tolerance (`be38d6e6`) | EXECUTION (keep) | `PRESEND_BOOK_REFRESH`, `PRESEND_TOUCH_TOL_TICKS` | yes | yes |
| Opening legs priced on one book; sibling re-priced when one leg is rejected (`adc4ef69`) | EXECUTION (keep) | `WW_OPEN_SYNC`, `OPEN_SIBLING_RESYNC` | yes | yes |
| Stale resting leg re-priced after 3 ticks (`adc4ef69`) | EXECUTION (keep) | `WW_STALE_LEG_TICKS` | yes | yes |
| Completion re-evaluated every step, capped at pair 0.96 (`adc4ef69`) | EXECUTION (keep) | `WW_COMPLETION_CONTINUOUS` | yes | yes |
| Opening pair pre-validated as a set, orphan leg withdrawn (`be38d6e6`, `2a460288`) | EXECUTION / SAFETY (keep) | `OPEN_PAIR_PREVALIDATE` | yes | yes |
| Never post a lone opening leg (`2f76f2db`) | SAFETY (keep; consistent with the reference, which always posted both legs) | `OPEN_PAIR_OR_SKIP` | yes | yes |
| Fast post-close tail, next-window preparation (`b8058e2a`) | EXECUTION (keep) | `FAST_TAIL`, `NEXT_WINDOW_PREP` | yes | yes |
| Account read moved before the decision (`ab4f0bf1`) | EXECUTION (keep) | `PREDECISION_ACCOUNT_READ` | yes | yes |
| Reservation checked before the single-use claim (`041c0528`) | EXECUTION (keep) | `RESV_PRECHECK_BEFORE_CLAIM` | yes | yes |
| Completion orders charged by worst-case loss (`041c0528`) | ACCOUNTING / reservation (keep) | `COMPLETION_BUDGET_PRIORITY` | yes | yes |
| Same-side extend may not push the floor below RETAIN x locked profit, RETAIN 0 (`041c0528`) | SAFETY (keep; not binding on the reference, whose 22 floors stayed above 0) | `EXTEND_PROFIT_GUARD` | yes | yes |
| Own settled-but-unbooked windows tolerated by the reserve allowlist (`ef2727ad`), accept-bound reconcile (`e652c6f5`) | ACCOUNTING (keep) | allowlist switches | yes | yes |
| Session report charges each order's venue fee once (`9242e8f5`) | ACCOUNTING (keep) | none (report) | yes | yes |
| Stale-refusal recompute (`e88833f1`) | EXECUTION (keep) | `STALE_REFUSAL_RECOMPUTE` | yes | hybrid path |
| Per-window size A/B and its arm limits (`ed01429d`, `544aed48`, `a778abd9`) | experiment | `SIZE_ALTERNATE` | yes | yes |
| **Maker-first hybrid replaces the Win-Win seed proposals** (`455e6e7f`) | **STRATEGY (controller swap)** | `MAKER_HYBRID` | **yes** | replaces it |
| Opening only while both mids are in 0.40-0.60, no opening after 60 s (`455e6e7f`) | **STRATEGY RESTRICTION** | hybrid `open_band`, `open_by_s`; env `MH_OPEN_BAND_LO/_HI`, `MH_OPEN_BY_S` | yes (defaults) | no |
| Opening 2 ticks under the reference price (`455e6e7f`, `c557ccb5`) | **STRATEGY (pricing)** | hybrid `open_ticks_below` (0..5) | yes (default 2) | no |
| 0.96 all-in pair ceiling, completion up to 0.98 (`2e1456c6`, `0c14ada3`) | STRATEGY RESTRICTION (not binding on the reference: 21 of 22 opening pairs were <= 0.96) | hybrid params | yes | no |
| Opening state machine: no same-side add before the pair completes; immediate taker recovery at <= 0.98 (`7c718287`, `d9b24c3b`, `c2c8bb95`) | **STRATEGY RESTRICTION** + taker | `MH_OPEN_STATES` | yes | no |
| Opening and cycle taker fallbacks (`455e6e7f`, `a3f32458`) | STRATEGY (taker; the reference was maker-only) | two `..._TAKER_FALLBACK` switches | yes | no |
| CYCLE initiating pairs of 0.50 shares, ladder-down, dynamic adds (`455e6e7f`, `59284a4c`) | STRATEGY | hybrid `cycle_qty`, `ld_*` | yes | no |
| Late-cycle profit guard, LATE 150 s (`50541b67`) | **STRATEGY RESTRICTION** | `CYCLE_PROFIT_GUARD*` | yes | no |
| Inventory planner: removes the fixed initiating pairs, adds only on a fallen side inside a risk budget (`917ecf67`) | **STRATEGY RESTRICTION** | `WW_INVENTORY` | yes | no |
| INIT pair pre-validate and partial recovery (`2e1456c6`, `fb8d55e8`), MH leg fill log (`d21f04d7`) | EXECUTION / logging (keep) | `MH_INIT_*`, `MH_LEG_FILL_LOG` | yes | hybrid path |
| Taker opening pair H1 (`17938f42`) | STRATEGY | `TAKER_OPEN` | no | no |

With `L5_BTC5M_MAKER_HYBRID` unset the executor reads nothing from the hybrid module, and the cycle guard and the
planner live inside the hybrid path, so they become inert. The Win-Win seed module gained 159 lines, all of them
the size A/B and the three corrections listed above. `l5_btc5m_controller.py`, `l5_btc5m_adaptive_completion.py`,
`l5_btc5m_dynamic_accum.py` and `l5_btc5m_c6_integrated.py` are byte-identical between the two releases.

## 4. Behaviour: reference versus C103 and the C104 design

C103 = campaign `btc5m-c103-20261215-1830z` on `c2c8bb95`: **LIVE SETTLED per lane ledger -$0.415 over nine
windows** (venue cross-check unreadable). C104's design adds the planner with a 0.05 risk budget.

| behaviour | reference (LIVE) | C103 / C104 | evidence |
|---|---|---|---|
| Participation | 24 of 24 windows opened; first order at median 16 s (arm A 7.7 s), latest 44 s | C103: 5 of 9 opened; C102: 5 of the first 6 placed no opening | approval queue 16:45Z and 19:46Z entries |
| Opening price range | no band. The first fill implies a mid outside 0.40-0.60 in 14 of 24 windows (**INFERRED** from fill price + the 5-tick offset, not from the logged book) | opening only inside 0.40-0.60 in the first 60 s | those 14 windows netted +$1.089; the 10 inside netted -$0.124 (both one-sided losses are among them) |
| Opening distance | each leg about 5 ticks under its own bid (measured 4.6-4.8c); opening pair cost median 0.895, range 0.76-0.98 | each leg 2 ticks under its reference, pair close to the 0.96 ceiling | reference initial-pair profit +$1.335 of the +$0.965 net |
| Second leg | maker only, re-priced; filled at median 58 s, 10 of 22 after 60 s, 3 after 120 s, latest 220 s | C103/C104: immediate taker recovery at <= 0.98 all-in, deadline 120 s after placement | C103 19:10Z: first recovery taker fill, then an accounting block |
| One-sided openings | 0 of 12 in arm A; 2 of 12 in arm B, both from a 7-10 s stale simultaneous send | addressed since by the stale-quote, sibling and pair pre-validation fixes | execution review sections 1 and 3 |
| Size of later adds | about 0.12 shares per add ($0.05 clip); matched grew beyond the opening in 12 of 24 windows (+$0.540), up to 1.00 matched | 0.50-share cycle legs (C103); C104 removes fixed cycles and adds <= 0.25 only on a fallen side | C103's three losing windows (-0.155, -0.20, -0.215) were each a 0.50-share post-opening leg filled into a move; the reference's eight small residuals cost -0.02 to -0.11 each |
| Orders per window | median 5, maximum 18 | not compared | per-window table |
| Taker | none; fees 0 | opening and cycle taker enabled | limits files |
| Blocks unrelated to strategy | 123 steps blocked by a reserve-allowlist race in 6 arm-A windows | fixed by the accounting changes above | execution review section 4 |

Not restrictions relative to the reference (so not worth relaxing on this evidence): the 60 s opening deadline
(latest reference first order 44 s), the 0.96 pair ceiling (21 of 22 opening pairs at or below it), the extend
profit guard at RETAIN 0 (no reference floor went below zero), pair-or-skip (the reference always posted two
legs). The late-cycle guard has no counterpart in the reference controller; the record does not show when the
reference's later pairs were bought, so its effect is unverified.

## 5. Ranked list: what to relax, and how

Every item is a configuration of an existing release. None changes a limit. None is approved or deployed.

| rank | change | how | recovers | keeps | conflicts / unverified |
|---|---|---|---|---|---|
| 1 | Run the reference controller on the C104 release | `a6ab5825` with `L5_BTC5M_MAKER_HYBRID` unset, both taker fallbacks unset, `L5_BTC5M_AB_ALTERNATE` empty (arm A), `L5_BTC5M_SIZE_ALTERNATE` unset (fixed 0.50, base limits). All other C104 switches unchanged | all five behaviours of section 4 at once: no band, 5-tick opening, maker completion, 0.12-share adds, repeat pairs | every execution, accounting and safety fix in section 3 | this exact configuration has never run live. Closest live run: `0ef7bd3d`, 2026-12-14 19:00Z, four windows, LIVE SETTLED -$0.0023. Byte-level parity with 0973c6bc rests on the commits' own parity tests, not re-run here |
| 2 | If the hybrid is kept: widen the opening band | `L5_BTC5M_MH_OPEN_BAND_LO` / `_HI` (allowed 0.05-0.95) on `a6ab5825` | participation in the 14-of-24 type of window | everything else | SIMULATED study on 91 recorded windows found wider bands worse for the hybrid with taker recovery; it has no live parity and tested a different opening distance |
| 3 | If the hybrid is kept: open 5 ticks under, not 2 | `open_ticks_below: 5` in `L5_BTC5M_MAKER_HYBRID_PARAMS` (allowed 0-5) | opening pair near 0.90 instead of near 0.96 | everything else | fill rate at 5 ticks under the hybrid's pair pre-validation is unmeasured |
| 4 | If the hybrid is kept: maker completion of the opening instead of immediate taker recovery | unset `L5_BTC5M_MAKER_OPEN_TAKER_FALLBACK` (taker off, as the reference) | completion at maker prices over up to about 220 s | no same-side add before the pair, if `MH_OPEN_STATES` stays ON | the hybrid's maker completion rungs are not the reference's completion logic; behaviour without the fallback under `MH_OPEN_STATES` is not verified here |
| 5 | If the hybrid is kept: small later adds | `cycle_qty` about 0.12 with the planner OFF, or the planner ON with its 0.25 clip | later pairs without 0.50-share single-leg risk | cycle guard | no settled evidence for either hybrid setting |

Recommendation: item 1. It is the only route that restores the demonstrated behaviour as a whole instead of
re-approximating it parameter by parameter inside a different controller, and it needs no new code. Items 2-5
are a fallback and are individually unproven.

Limits and authority: the approved limits (window loss 0.50, unmatched 0.40, per side 1.20, exposure 2.00, daily
loss 5.00, campaign loss 2.00) are untouched by every item. Any live use needs the owner's explicit approval for
the exact SHA and settings and a fresh preflight.

## Sources

- Packages (session scratch, not committed): reference `go20`, unapproved arm-A draft `go21`, C104 `go26/C104_0000`.
- Reconciliation report and execution review of `btc5m-ab-20261214-0525z` (session scratch, not committed).
- Issue #251 comments 1-753 (REST, read-only); `APPROVAL_QUEUE.md` and `L5_STATUS.md` on
  `dev/l5-recorder-depth-trades`.
- `git log` / `git diff 0973c6bc..a6ab5825 -- src`; module documentation of `l5_btc5m_maker_hybrid.py`,
  `l5_btc5m_winwin_seed.py`, `l5_btc5m_completion_priority.py`, `l5_btc5m_cycle_profit_guard.py` and the
  executor's step ordering at `a6ab5825`.

---

# Part 2 (2026-12-15 late): verifying the reference configuration on a6ab5825

Question: does the drafted configuration (`REF_DRAFT` = the C104 configuration with the hybrid, both taker
fallbacks, size alternation, the planner and A/B alternation blanked) make `a6ab5825` trade like the 0973c6bc
campaign's arm A? Offline only. Nothing deployed; C104 untouched.

## Verdict

1. **As drafted, no.** Four switches that remain ON change the order stream. Blank them and `a6ab5825` sends
   exactly what `0973c6bc` sends (SIMULATED, 9 of 9 scenarios).
2. The four are `L5_BTC5M_WW_OPEN_SYNC`, `L5_BTC5M_OPEN_SIBLING_RESYNC`, `L5_BTC5M_WW_STALE_LEG_TICKS` and
   `L5_BTC5M_WW_COMPLETION_CONTINUOUS`. They are the "execution corrections v2" written for this controller, but
   they change its opening patience and completion re-pricing, which is the behaviour to be restored.
3. No code default changed the reference controller: the same configuration on both releases is identical.
4. Every hybrid, cycle-guard, planner and size key that stays set is inert with the hybrid off.
5. Maker-only holds by three independent gates. No non-post-only order was sent in any run.
6. Use arm A (A/B alternation empty), as drafted.

## Recommended feature set, relative to `go26/feat_ref.json`

| key | change | reason |
|---|---|---|
| `L5_BTC5M_WW_OPEN_SYNC` | `"ON"` -> `""` | required for parity |
| `L5_BTC5M_OPEN_SIBLING_RESYNC` | `"ON"` -> `""` | required for parity |
| `L5_BTC5M_WW_STALE_LEG_TICKS` | `"3"` -> `""` | required for parity |
| `L5_BTC5M_WW_COMPLETION_CONTINUOUS` | `"ON"` -> `""` | required for parity |
| `L5_BTC5M_EXTEND_PROFIT_GUARD` | `"ON"` -> `""` | optional, recommended: a strategy guard written for the hybrid, not in the reference |
| `L5_BTC5M_COMPLETION_BUDGET_PRIORITY` | `"ON"` -> `""` | optional, recommended: it can only lower the cap for openings and adds; its multi-window effect on this controller is unverified |

Everything else in `feat_ref.json` stays as drafted. The two optional rows did not change any simulated order
(identical with or without them), so they are a fidelity judgment, not a measured effect. Keeping them is
defensible; blanking them removes two layers the reference never had.

## 1. Key by key: REF_DRAFT against the reference arm-A configuration

Line numbers are `src/l5_btc5m_execution.py` at `a6ab5825` unless another file is named. "Sim" = the add-one
test below: the reference configuration plus this key alone, compared with the reference.

| key(s) in REF_DRAFT, not in the reference | on the seed path | gate | class | sim |
|---|---|---|---|---|
| `MAKER_HYBRID=""`, `MAKER_HYBRID_PARAMS`, `MH_OPEN_STATES`, `MH_OPEN_REF_BID`, `MH_INIT_PAIR_PREVALIDATE`, `MH_INIT_PARTIAL_RECOVERY` | INERT | hybrid switch is exact `YES` (`l5_btc5m_maker_hybrid.on`); every hybrid step and every `config()` read sits under `_mh_on` (6245-6296, 9004, 9605, 9644, 9925, 10586) | - | identical |
| `MAKER_OPEN_TAKER_FALLBACK=""`, `MAKER_CYCLE_TAKER_FALLBACK=""` | INERT | exact `YES`, and only read inside the `_mh_on` block (6258, 6269) | - | identical |
| `CYCLE_PROFIT_GUARD` (+`_MODE`, `_LATE_S`) | INERT | used only in the hybrid's risk function (`_mh_risk_fn`, 7216) | - | identical |
| `WW_INVENTORY=""`, `WW_INVENTORY_PARAMS` | INERT | exact `ON`; used only in the hybrid's risk function (7257) | - | identical |
| `SIZE_ALTERNATE=""`, `SIZE_AB_QTYS`, `SIZE_S1_LIMITS` | INERT | exact `ON` (`l5_btc5m_winwin_seed.py` 144); fixed 0.50 opening and base limits apply | - | identical |
| `AB_ALTERNATE=""`, `PREOPEN_ARMING=""`, `SIMUL_OPEN=""`, `AB_T0` | arm A in every window | `ab_alternate_on` exact `ON` | reference arm A | identical |
| `WW_OPEN_SYNC=ON` | **ACTIVE, changes strategy** | `l5_btc5m_winwin_seed.py` 1122 | opening re-pricing | **differs 8 of 9** |
| `OPEN_SIBLING_RESYNC=ON` | **ACTIVE, changes strategy** | executor, flat-window opening | opening re-pricing | **differs 8 of 9** |
| `WW_STALE_LEG_TICKS=3` | **ACTIVE, changes strategy** | `l5_btc5m_winwin_seed.py` 1121 | completion / leg re-pricing | **differs 8 of 9** |
| `WW_COMPLETION_CONTINUOUS=ON` (cap 0.96 is a code constant) | **ACTIVE, changes strategy** | `l5_btc5m_winwin_seed.py` 1123 | completion patience and price | **differs 8 of 9** |
| `EXTEND_PROFIT_GUARD=ON` | ACTIVE; refuses a same-side add that takes the worst case (all outstanding orders counted) below 0 once a profitable pair is locked | `l5_btc5m_completion_priority.py` | strategy guard | identical (never bound) |
| `COMPLETION_BUDGET_PRIORITY=ON` | ACTIVE; lowers the reservation cap for openings and adds, raises it for completions | 5117, 10212 | reservation policy | identical (single window) |
| `RESV_PRECHECK_BEFORE_CLAIM=ON` | ACTIVE; a cap refusal no longer spends the single-use claim | same module | execution (keep) | identical |
| `OPEN_PAIR_OR_SKIP=ON` | ACTIVE only when a flat opening set fails its whole-set pre-check | 3108 | safety (keep) | identical |
| `OPEN_PAIR_PREVALIDATE=ON` | ACTIVE; both legs reserved and checked before either POST | 3135 | execution / safety (keep) | identical |
| `PRESEND_BOOK_REFRESH=ON`, `PRESEND_TOUCH_TOL_TICKS=1,2` | ACTIVE; refuses a send when the own-side bid moved more than the tolerance since the decision | 2928-2990 | execution (keep) | identical (book never moves between decision and send in the sim) |
| `PREDECISION_ACCOUNT_READ=ON` | ACTIVE; account reads moved before the decision | executor | execution (keep) | identical |
| `STALE_REFUSAL_RECOMPUTE=ON` | ACTIVE only after a stale refusal | executor | execution (keep) | identical |
| `FAST_TAIL`, `NEXT_WINDOW_PREP`, `LATENCY_MEASURE` | ACTIVE between windows; timing and logging only | runner | execution (keep) | identical |
| allowlist lag tolerance, `CAMPAIGN_RECON_ACCEPT_BOUND`, `RESIDENT_WHEN_DISARMED` | accounting / operations | publisher-facing and boot paths | keep | not in the sim |

Changed values: only ids, times and expiries. Removed keys: none (A/B alternation is blanked, which is arm A).
The limits file is byte-identical to the reference's, including `taker_allowed: false`.

**Fast tail and arm A.** In the live reference the fast post-close tail was gated on the *current* window's arm,
so every arm-A window inherited a fast tail from the preceding arm-B window (preflight about 3.7 s into the
window, first order at median 7.7 s). `FAST_TAIL=ON` therefore reproduces what arm A actually experienced.

**Code defaults with no key.** None found. The reference configuration on `a6ab5825` is order-for-order identical
to `0973c6bc` (below), and `l5_btc5m_controller.py`, `l5_btc5m_adaptive_completion.py`,
`l5_btc5m_dynamic_accum.py` and `l5_btc5m_c6_integrated.py` are byte-identical between the two releases.

## 2. Decision parity through the real code path (SIMULATED)

Method. Each release was extracted with `git archive` and run in its own subprocess: the production runner,
controller and executor against the seed controller's scripted venue (`tests/test_l5_btc5m_winwin_live_fix2.Sim`,
which exists unchanged at both releases). Nine five-minute price paths: oscillating, one-way fall, flat near
0.50, low (about 0.27) and high (about 0.78) oscillation, up-trend, reversal, fast oscillation, drop-and-recover.
Compared: every venue send (time, side, price, quantity, post-only, reason) and every cancel, in order.
Driver: `reference_parity_driver.py`; results: `reference_parity_results.json`.

| run | identical to the reference | sends / cancels (9 windows) | most sends in a window | windows with a fill |
|---|---|---|---|---|
| 0973c6bc + reference arm-A configuration | - | 60 / 46 | 13 | 9 |
| a6ab5825 + the same configuration | 9 of 9 | 60 / 46 | 13 | 9 |
| a6ab5825 + REF_DRAFT | **1 of 9** | 159 / 146 | 26 | 8 |
| a6ab5825 + REF_DRAFT, four corrections blank | 9 of 9 | 60 / 46 | 13 | 9 |
| the above, plus the two optional rows blank | 9 of 9 | 60 / 46 | 13 | 9 |

Add-one attribution (reference configuration plus one switch, on `a6ab5825`): each of the four corrections alone
differs on 8 of 9 (all but fast oscillation); every other group is identical on 9 of 9.

What the four do in the simulation:

- **Open sync and sibling resync.** Whenever one resting opening leg is re-priced, the other is withdrawn and
  both are re-priced on the new book. The reference left the other leg resting. Result: 2-6x the orders per
  window, and in three paths (flat, high oscillation, one-way) no opening fill at all where the reference filled.
- **Stale-leg re-price.** A resting leg more than 3 ticks behind its target is re-priced. It completed the pair
  in the reversal path where the reference stayed one-sided, and left the oscillating path one-sided where the
  reference completed. Mixed.
- **Continuous completion.** Re-evaluates the completion every step, capped at a 0.96 pair. It completed the
  low-oscillation path where the reference stayed one-sided and was cheaper in the oscillating path; in
  drop-and-recover it paid 0.67 for a leg the reference got at 0.46.
- All four together (REF_DRAFT): one path (flat) ends one-sided at -0.255 worst case where the reference locked
  +0.010; the one-way path ends with no trade, where the
  reference took a one-sided position (worst case -0.325).

Necessary fix or suppression? They were written after the reference campaign to address one live event (0610z:
a venue-rejected leg re-placed on a new book while its sibling stayed 18 ticks stale) and the review's
completion re-price suggestion. That event was in arm B. In arm A the reference opened two-sided in 12 of 12
windows without them. They are not separable into a "fix" part and a "behaviour" part by configuration: each is
one switch. **LIVE** support, weak (n=4): the only campaign that ran them on this controller
(`0ef7bd3d`, 2026-12-14 19:00Z) placed 36, 26, 11 and 8 orders per window against the reference's median 5 and
maximum 18, had two windows with a single filled order, and settled -$0.0023. The per-window order cap is 40.

Limits of this test (all **unverified** by it):

- Synthetic paths and a 5-second step; fills occur only when price trades through. It shows what the code sends,
  not what fills live.
- Fault-conditional switches were never triggered: the simulated book does not move between decision and send,
  the venue does not reject, and reservations do not run short. "Identical" for `PRESEND_BOOK_REFRESH`,
  `OPEN_PAIR_OR_SKIP`, `OPEN_PAIR_PREVALIDATE`, `STALE_REFUSAL_RECOMPUTE` and `RESV_PRECHECK_BEFORE_CLAIM` means
  "no effect when nothing goes wrong". Their own unit tests exist at `a6ab5825`
  (`tests/test_l5_btc5m_exec_corrections_v3.py`, `tests/test_l5_btc5m_open_pair_or_skip.py`,
  `tests/test_l5_presend_and_venue_replacement.py`); I did not re-run them.
- **The largest open suppression risk is the pre-send check.** Live at 19:00Z with the exact rule it refused 35
  sends in four windows. The 1/2-tick tolerance was added for that; per the code's own record 19 of the 35 were
  single-tick moves. The tolerant version has never run live on this controller. Watch the count of
  `PRESEND_BOOK_STALE` refusals in the first windows. It is a necessary fix (the -0.265 loss at 0710z was a
  10-second stale send), so it stays ON.
- Single window only: cross-window reservation effects (`COMPLETION_BUDGET_PRIORITY`, prior-window holds under
  the 2.00 exposure limit) are not exercised.

## 3. Maker-only

Under the recommended configuration no code path can send a taker order. Three gates, each sufficient:

1. **Adapter hard block.** `_order_fault` returns `TAKER_NEVER_SENT` for any order that is not post-only unless a
   taker grant is in force (4714).
2. **Envelope.** `l5_persistent_mode.may_submit` refuses any non-post-only order with `MAKER_ONLY` when the
   standing envelope has `taker_allowed` false (`l5_persistent_mode.py` 588). REF_DRAFT's envelope has it false.
3. **Switches.** Every taker path needs its own exact-value switch, and none is set:
   `L5_BTC5M_TAKER_COMPLETION=NO` (needs `YES`, and the envelope grant, 2258-2282);
   `L5_BTC5M_RECOVERY_TAKER` absent (needs `YES`, 1775); `L5_BTC5M_TAKER_OPEN` absent (6298);
   the hybrid's opening and cycle fallbacks need the hybrid `YES` and their own `YES` (6246-6278).

The seed module itself can only propose post-only orders (its module contract). Across all 19 simulated runs, 0 of
1,506 sends were non-post-only.

## 4. Arm

Arm A. Live it was 12 of 12 two-sided and +$0.7653; arm B's two one-sided losses came from its simultaneous
send on a 7-10 s old book. Pricing and sizing code is the same in both arms. No evidence favours B.

## 5. The $0.1557 without an account line

The three windows are 0525z (+0.0272), 0715z (+0.0285) and 0720z (+0.1000).

**Already closed at the venue-P&L level** by a third session report (account reconciliation, uncommitted
scratch): the venue-authoritative trading-only P&L of the account read -74.3579 before the campaign and -73.3927
at 07:22:39Z, a change of **+0.9652, equal to the reconstruction to four decimals**. The split is +0.0624 before
the lane's first reading, +0.8053 between its readings, +0.0975 after. The earlier -0.0042 gap is a timing
artefact: the venue books matched-pair P&L when the pair completes, not when the window settles, so splitting by
settlement time misallocates across the edges. 0720z's +0.10 landed at 07:22:39Z; a later lane recovery line
confirms its settlement at +0.10. I read this report; I did not re-derive it from the raw rows.

Still open, and what would close it (no venue query was made):

- **Cash.** `redemption_total_usd` is null in all 24 session reports, and the trading-only figure is P&L rows,
  not a balance. Closing evidence: the account's balance or cash-ledger lines showing the redemption credit for
  each of the 24 markets (or one balance reading before 05:25Z and one after the last redemption, net of
  transfers), plus confirmation of no transfers or incentive payouts in the span.
- **A reading after 07:22:39Z.** None exists in the logs; one later venue-authoritative reading with no BTC5m
  activity in between would show the figure held.
- **Separate item, also "$0.16".** The reserve list carries one historical market from 2026-11-16 at a
  worst case of -$0.16 (settlement unknown, allowlisted). It is not part of this campaign and contributed 0 to
  the +0.9652. Closing evidence: that market's venue settlement record and the position or redemption line for
  it. If this is the $0.16 the owner means, it is an account-level reserve item, not a gap in the baseline.

Status of the baseline: **LIVE SETTLED and venue-P&L-confirmed at +$0.9652; not cash-confirmed.**

---

# Part 3: final configuration (`REF_DRY`) against the reference, point by point

Owner decision recorded by the coordinator: the four switches are blank; `EXTEND_PROFIT_GUARD` and
`COMPLETION_BUDGET_PRIORITY` stay **ON** (this supersedes the two optional rows in Part 2); arm A.

**Parity re-run on the built package.** The non-secret strategy keys of `go26/REF_DRY/lv.min.json` were run
through the same driver on `a6ab5825`: **9 of 9 scenarios identical** to `0973c6bc` + the reference arm-A
configuration (SIMULATED). Its strategy keys equal the set tested in Part 2 key for key; `taker_allowed` is
false; the dollar limits and seed parameters equal the reference package's.

Build note: `make_c96.sh` could not blank the four switches (its base lane variables already carry them ON and
they were not in its override list). The coordinator built `REF_DRY` with a copy that overrides them. Check on
the real package: all four must be `""` or absent in the final `lv.min.json`.

## The six points

"Sim" columns are SIMULATED and are equal for the reference and for `a6ab5825` + `REF_DRY` in every cell
(the runs are identical). "Live reference" is the 0973c6bc campaign (LIVE SETTLED; arm A unless stated).

| point | sim: 0973c6bc reference | sim: a6ab5825 + REF_DRY | live reference |
|---|---|---|---|
| 1. Opening frequency | 9 of 9 windows opened, both legs at the first step | same | 24 of 24 opened; arm A first order at median 7.7 s, latest 25.9 s |
| 1. Price admission | own-side bids from 0.26 to 0.77 admitted; no band | same | first fills imply mids outside 0.40-0.60 in 14 of 24 windows (INFERRED) |
| 2. Quote distance | 4 ticks under each own-side bid, both legs, 9 of 9 | same | 4.6 ticks measured (arm A) |
| 2. Opening pair cost | 0.90 posted in 9 of 9 | same | median 0.90, range 0.76-0.92 (arm A) |
| 3. Re-pricing | 0-11 cancel/re-place cycles per window (46 cancels in 9 windows); the other leg is left resting | same | median 4.5 orders per window, maximum 12 (arm A) |
| 3. Persistence of the second leg | second side filled 20-240 s after the first; latest completion at 260 s; 4 of 9 windows never completed | same | second side at median 58 s, latest 102 s (arm A), 220 s (arm B); 12 of 12 completed |
| 4. Add sizing and replenishment | **not exercised**: every simulated order is the 0.50 opening size; no later add was proposed in either release | same | adds of about 0.12 shares; matched grew beyond the opening in 5 of 12 arm-A windows (12 of 24 overall) |
| 5. Residual exposure | at most 0.50 shares unmatched, at most $0.335 at cost, inside the $0.40 limit; 4 of 9 windows end 0.50 one-sided | same | arm A: residual in 3 of 12 windows, at most 0.37 shares, -$0.179 in total; no one-sided opening |

Point 4 is the gap in the simulation: its scenarios never reach the accumulation branch, so parity of add
sizing rests on the code (the accumulation, completion and controller modules are byte-identical between the
releases, and the same configuration gives identical streams), not on an exercised comparison. It is also the
branch where the two retained guards act, so their effect on reference adds is **unverified** and has to be
watched live.

## 6. Still-active fixes and guards: what they emit, and whether a firing can cost a reference decision

Fault injection (SIMULATED, `a6ab5825` + `REF_DRY`, all 9 scenarios each): the fault was forced once and the
window compared with the un-faulted run.

| mechanism | log string(s) | fires when | classification | forced in the driver |
|---|---|---|---|---|
| Pre-send book check, tolerance 1,2 | refusal `PRESEND_BOOK_STALE` with detail `why`: `PRESEND_TOUCH_MOVED`, `PRESEND_WOULD_CROSS`, `PRESEND_OFFER_ABOVE_LIMIT`, `PRESEND_BOOK_UNREADABLE`, `PRESEND_DECISION_BOOK_UNREADABLE`, `PRESEND_PRICE_UNREADABLE`, `PRESEND_READER_NOT_WIRED`, `PRESEND_READ_RAISED:*`; step field `presend_aborted` | own-side bid fell more than 1 tick or rose more than 2 since the decision, or the order would cross, or the fresh quote is unreadable | `WOULD_CROSS` and unreadable: NECESSARY SAFETY. `TOUCH_MOVED`: necessary once, **an unintended restriction if it repeats** on the same leg | opening leg stale: the pair went out 0.2 s later in the same step, same prices, 9 of 9 windows end as un-faulted. First order after a fill stale: re-sent 0.2 s later; 9 of 9 same fills |
| Stale-refusal recompute | event `STALE_REFUSAL_RECOMPUTE` | right after a pre-send refusal: one immediate re-decision | helper, restores the decision | it is what produced the 0.2 s re-send above |
| Pair pre-validation | `PRESEND_SIBLING_STALE`, `OPEN_PAIR_SIBLING_NOT_DEFERRED`, `PREVALIDATE_ROLLBACK`, `OPEN_PAIR_ORPHAN_WITHDRAWN` | one opening leg cannot be reserved or is stale (neither is sent); or the venue drops one leg after accepting both (the other is withdrawn) | NECESSARY SAFETY (prevents a lone opening leg); a restriction only if it repeats every step | venue drops leg 2: the resting leg was withdrawn at 5 s and a fresh pair posted at 10 s; all 9 windows traded; none ended worse than un-faulted |
| Pair-or-skip | `OPEN_PAIR_OR_SKIP`, `SET_PRECHECK:<why>`, `WINWIN_SET_PRECHECK:<why>` | flat window and the two-leg set fails its whole-set check, or leg 2 is refused after leg 1 | NECESSARY SAFETY for one step; **restriction if it persists** (no opening for the window) | leg 2 refused: neither leg stayed; the pair was posted at the next step (5 s); fills as un-faulted in 9 of 9 |
| Reservation pre-check | `SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_CAP` with detail `precheck: true`; `SHARED_RESERVATION:<reason>` when unreadable | the order does not fit the shared reservation cap | NECESSARY SAFETY (the cap is the limit). Without it the same refusal would also burn the single-use claim (`AUTHORIZATION_ALREADY_USED` on retry) | not forced separately (same path as the leg-2 refusal) |
| Pre-decision account read | none of its own; event `PREDECISION_SNAPSHOT` | every step | timing only | - |
| Fast tail / next-window preparation | none | between windows | timing only | - |
| **Extend profit guard (retained)** | refusal `PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR`; also `PROFIT_GUARD:STATE_UNREADABLE`, `PROFIT_GUARD:RETAIN_UNREADABLE`; set-level `why: PROFIT_GUARD` | a profitable pair is locked and a same-side add on the larger side would take the worst case (every outstanding order counted as filled against us) below zero | **can be an UNINTENDED RESTRICTION**: this is exactly a reference "extend". Each such line on an add the reference would have placed is a suppressed decision | not forced; never fired in the simulation because no add was proposed |
| **Completion budget priority (retained)** | no refusal string of its own. Evidence in each order's `exposure.completion_priority`: `kind` (`COMPLETION` / `ADD`), `priority`, `cap_usd`, `base_cap_usd`, `headroom_usd`. A suppression shows as `SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_CAP` on an order whose `kind` is `ADD` and whose `cap_usd` is below `base_cap_usd` | an opening or add when unmatched inventory exists somewhere: its cap is lowered by the headroom reserved for completion | **can be an UNINTENDED RESTRICTION** on openings and adds; it never restricts a completion | not forced; single-window simulation |

In every forced case the reference decision was resumed within the same or the next step. No fault lost a
window.

## Strings to watch live

Count per window, and for each note whether the same order went out on a later step.

1. `PRESEND_BOOK_STALE` (with `why`). Expected occasionally. Concern: the same leg refused on consecutive steps,
   or an opening or completion that never goes out.
2. `PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR`. Any occurrence is a suppressed reference add; record side, price,
   quantity and the `worst_before` / `worst_after` in its detail.
3. `SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_CAP` where `exposure.completion_priority.kind` is `ADD` and
   `cap_usd` < `base_cap_usd`: a suppression by the budget priority. With `cap_usd` = `base_cap_usd` it is the
   ordinary limit.
4. `OPEN_PAIR_OR_SKIP`, `SET_PRECHECK:*`, `WINWIN_SET_PRECHECK:*`, `PRESEND_SIBLING_STALE`,
   `OPEN_PAIR_SIBLING_NOT_DEFERRED`: an opening held back. Concern if a window never opens.
5. `OPEN_PAIR_ORPHAN_WITHDRAWN`, `PREVALIDATE_ROLLBACK`: a leg withdrawn; expect a fresh pair next step.
6. `PROFIT_GUARD:STATE_UNREADABLE`, `SHARED_RESERVATION_UNREADABLE`, `AUTHORIZATION_ALREADY_USED`: should not
   appear; each blocks orders until it clears.

Reference yardsticks for the first windows (arm A, LIVE): opens in every window, first order within about 10 s,
both legs about 5 ticks under their bids, pair cost about 0.90, about 5 orders per window, second side filled
within about a minute, later adds of about 0.12 shares.
