# BTC5m maker hybrid: campaign envelopes (DRAFT, NOT APPLIED)

Status: **draft only**. Nothing here has been applied. No variable is set, nothing is deployed
or armed, and no order has been sent. Owner issue #251. Offline evidence lives on branch
`dev/l5-btc5m-hybrid-variants` (`analysis/l5/btc5m_hybrid_act/VARIANTS.md`). That evidence
**does not establish profitability**. On every held-out tape the pure-maker arm's CI includes zero.

Campaigns run in sequence and never overlap: **(1) maker → (2) taker completion → (3) combined**.
Only one controller is active at a time. Each campaign needs its own explicit owner
authorization, and the outcome of one never authorizes the next.

## Pre-campaign gate (read-only, immediately before any start)
Every live headroom figure must be **re-verified read-only right before the campaign**. The
figures below are last-known values, not current ones:

| figure | last known | campaign requirement |
|---|---|---|
| lifetime own result incl. basis | about −90.54 | report it; no change |
| equity-baseline room | about 0.39 | must be ≥ campaign loss stop (0.30), else NO-GO |
| portfolio room | about 6.05 | must be ≥ max campaign exposure (0.60), else NO-GO |
| daily halt | 50 | unchanged |
| account ceiling | $85 (existing) | unchanged, preserved |

Also required: production confirmed on the release SHA below and still disarmed, watchdog
healthy, account reconciliation clean (lane = ledger = cash within $0.005), and no unrelated
residual exposure.

## 1. Maker campaign (first)
- Release: branch `release/l5-btc5m-maker-hybrid-rc`, code SHA `021d682379beb1dbe48912c1df54ef542d2da3c2` (envelope docs are later doc-only commits). Base is 09db3e8f4
  plus lifecycle 2ba39fc56 and readiness persistence b42a4b641.
- Window: **2 hours / 24 consecutive BTC5m windows**. UTC start `<YYYY-MM-DDTHH:MM:00Z>`,
  UTC end `<start + 2h>`. The approval document lists exactly those 24 window starts.
- Flags: `L5_BTC5M_CONTROLLER=ON`, `L5_BTC5M_MAKER_HYBRID=YES`.
  `L5_BTC5M_MAKER_HYBRID_TAKER` stays **unset**; if it is set, the controller fails closed.
  The straddle is not consulted while the hybrid is on.
- No taker. No capital increase. Every existing limit is unchanged, including the $85
  ceiling, `max_exposure_usd` 5.00, the daily halt of 50, the window order cap and the shared
  reservation.
- Numeric caps, all within the existing caps:
  - clip 0.05 shares per order, which is about ≤ $0.05 notional;
  - at most 6 clips (0.30 sh) per side per window;
  - at most 1 resting order per side;
  - no new orders after t = 270 s.
- Worst-case cost per window is ≤ 0.60 sh × price, so ≤ $0.60. Offline worst window at this
  clip was about −$0.07.
- Loss stops (settled, venue-confirmed):
  - **per window −$0.20**: stop and do not continue;
  - **cumulative −$0.30**: halt the campaign. This is below the 0.39 equity room.
- Any UNCERTAIN order or reconciliation break halts the campaign. There is no auto-restart
  after a crash or after completion.
- Reported separately for each window:
  - venue-confirmed fills (maker vs taker, where taker must be 0);
  - markouts at 5/15/30/60 s;
  - matched and residual P&L;
  - settlement;
  - paid rewards (only when credited).
- Labels follow submitted → filled → settled → realized.

## 2. Taker-completion candidate (only after a clean maker campaign; SEPARATE authorization)
- **Not implemented in this release.** It needs a new release that wires a completion-only
  taker behind `L5_BTC5M_MAKER_HYBRID_TAKER`, plus fresh tests.
- Scope: completion only. There is no offensive or same-side taker entry.
- Caps:
  - per-order notional ≤ **$0.10**;
  - modelled fee theta 0.095 rounded to the cent;
  - per-order fee cap **$0.01**, refused above that;
  - total taker notional ≤ **$1.00** per campaign;
  - total taker fees ≤ **$0.10** per campaign.
- Same 24-window shape and the same loss stops.
- Requires the owner's explicit written authorization naming the SHA, the fee cap and the
  notional caps.
- Offline note: this arm did not improve on pure maker, so it is a validation of mechanism,
  not of economics.

## 3. Combined inventory-aware maker + taker
- This is the target. Its offline evidence is the weakest, so it comes last.
- It requires both campaigns above to complete cleanly, a new release, and separate
  authorization.
