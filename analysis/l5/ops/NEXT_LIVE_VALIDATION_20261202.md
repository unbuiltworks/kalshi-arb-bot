# Next bounded live validation: plan and approval wording (2 Dec 2026)

**Status: prepared, NOT deployed, NOT armed.** Production remains on
`release/pmus-integrated-a2290e996 @3523dd94e`, locked since 06:30:04Z.

## What the candidate contains

Integration branch `dev/l5-hybrid-integ` (base `e4df6c228` = the averaging-down
gate branch). Every behaviour change is behind a flag that is off by default.

| Change | Source branch | Default | Effect when on |
|---|---|---|---|
| Pinned game kept when flat/idle | cb6d55699 (in base) | always | no release/reselect of the pin while idle |
| Averaging-down gate | fee5edd0d (in base) | off | same-side buy below avg cost needs fair age <= MAX_AGE_S and extra edge |
| Trend-aware accumulation | dev/l5-trend-accumulation 3200cfc43 | off | refuses new same-side buys while fair AND book are falling together; never sells; a falling book with a stable fair is still bought |
| Taker fee model (0.0695 API, banker's per fill) | dev/l5-maker-taker 16f8f2a9c | always | estimates / disabled taker paths only; no order decision changes while takers are off |
| Shadow maker/taker decision | dev/l5-maker-taker 16f8f2a9c | off | `TAKER_SHADOW` log lines, `executed:false`; cannot send |
| Evidence on ORDER/FILL lines (`ev`) | dev/l5-evidence-capture f7d7f016e | **on** | fair source/age, US touch with sizes; memory reads only |
| 5-level depth + 1/s fair tape for the active market | dev/l5-evidence-capture f7d7f016e | **on** | written to the existing tape on the volume, bounded non-blocking queue |
| Taker shadow reads the depth tape | integration commit | with shadow | removes `book_stale` UNEVALUABLE when the tape has depth |

## Proposed validation profile (maker-only)

Identical to the MIN–POR run except the three flags marked NEW. Every variable
not listed (including `PMUS_BEST_BID_ACQ_RECENTRE`) stays exactly as set on
deployment 54557d4e; only the NEW lines and the pin are written.

```
PMUS_RN1_PIN=<owner-chosen live game slug>  PMUS_TWO_SIDED_MAX_MARKETS=1
PMUS_BEST_BID_MODE=1 PMUS_BEST_BID_LEVELS=0 PMUS_BEST_BID_PAIR_ADMIT=1
PMUS_BEST_BID_ACQ=favorite PMUS_BEST_BID_ACQ_HYST=0.02 PMUS_BEST_BID_ACQ_SIMPLE=1
PMUS_BEST_BID_ACQ_LADDER=3 PMUS_BEST_BID_ACQ_OFFSET_TICKS=1 PMUS_BEST_BID_ACQ_CLIP=0.2
PMUS_BEST_BID_ACQ_AVGDOWN_EDGE=0.01 PMUS_BEST_BID_ACQ_AVGDOWN_MAX_AGE_S=5   # NEW
PMUS_BEST_BID_ACQ_TREND=1                                                  # NEW (block only)
PMUS_BEST_BID_TAKER_SHADOW=1                                               # NEW (log only)
```

Unchanged hard limits: residual cap $1.00, $12 per market, pair cap 0.97,
campaign stop $3 (counts resting orders), open pace 12/min, late cutoff on,
one market, maker-only (post-only), no taker, fail-closed account-risk gate,
watchdog unchanged. No capital increase. No automatic relaunch.

Not enabled: `_TREND_BASE_LEVELS`, `_TREND_FULL_EDGE`, `_TREND_HEDGE` (replays
neutral-to-negative or only shrink size).

## What it is meant to show (and what it cannot)

- Action-by-action: every order and fill carries fair age and touch size, so
  each averaging-down or trend refusal can be judged against the fair at the
  time.
- Whether the averaging-down gate and the trend block cut residual inventory
  in a live game. Replays: exposure falls; settled P&L direction is NOT robust
  (one game; depends on the hedge model). This is evidence collection, not a
  profit claim.
- Taker: shadow lines with real depth give the first evaluable crossing
  decisions. They produce no P&L and authorise nothing.
- Rewards: expected PAID = $0 at this size (below the $1 venue minimum).

## Exact approvals required (separately)

1. **Deploy the disarmed RC** `<RC branch @ sha>` to `pmus-spring-l5-probe`,
   locked (current lock window kept, no window open), with the three NEW flags
   above set. Evidence capture defaults on.
2. **Open one live window** for `<slug>` from `<start>` to `<end>` UTC on that
   deployment, with the limits above. Relock at the end; no automatic repeat.

Not requested: taker execution, capital or limit increases, allowlist changes,
publisher deploy, service retirements (separate approvals pending).

## Regression evidence

On `dev/l5-hybrid-integ` before the RC commit:

- Full suite, sequential: 26 failed, 8,252 passed, 28 skipped, 1 xfailed.
  The failing set is identical to the 26 baseline failures (0 new, 0 fixed).
- Flag-off equivalence harness, 4 configurations (`AB_SLOTS=3`;
  `AB_SLOTS=4 AB_PD=1 AB_ROT=1`; `AB_SLOTS=2 AB_PS=1 AB_ROT=2 AB_SAFETY=1`;
  `AB_SLOTS=3 AB_PILOT=6.5 AB_REPORT=1`): byte-identical to the 3bedcf3ed
  references qa1-qa4. (The evidence branch's report of qa3/qa4 not
  reproducing came from running two different configurations.)
- Route B stress (`AB_STRESS_ROUTE_B=1 AB_STEPS=400`): exit 0; order stream
  and stdout identical to the reference.
- Route B with the three NEW flags on: exit 0, zero error kinds, all 92 sends
  post-only. (Route B is not the simple profile, so trend/shadow do not fire
  there; see next item.)
- `tests/test_pmus_hybrid_validation_profile.py`: the simple profile with all
  three NEW flags on together: maker-only sends, `TAKER_SHADOW` lines with
  `executed:false`, a deteriorating history refuses adds and sells nothing.
- `tests/test_pmus_taker_shadow_depth_tape.py`: the shadow reads the tape's
  5-level depth for both sides; unknown market or no tape gives None.
