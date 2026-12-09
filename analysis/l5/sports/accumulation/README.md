# Sports Win-Win accumulation (P1) — bounded validation PROPOSAL

Status: **offline implementation only, default OFF. Proposal, not an approval.**
Issue #251 P1 roadmap. Nothing here arms, deploys, sends orders, grants taker
permission or changes a limit. Any live step needs the owner's explicit
approval, in their own words, for an exact commit SHA.

## What exists

- `src/sports_winwin_maker.py`: `accumulate()` extends the existing Sports
  Win-Win maker (`decide()` is unchanged). Per side it returns
  NONE / KEEP / NEW / REPLENISH / REPLACE / CANCEL for the single maker order.
  - marginal binary terminal payoff: delta payoff vector YES/NO (+VOID when
    `void_px` is set), all-in cost (PMUS maker fee 0, taker fee 0.0695 θ);
  - marginal EV from the side's least favourable fair-band value less a
    conditional-on-fill adverse-selection haircut (default $0.02/contract);
  - incremental worst floor, worst imbalance and exposure over every corner of
    the resting orders (pending orders are exposure);
  - same-side EXTEND whenever marginal EV > 0 within the limits; asymmetric
    inventory allowed; the opposite side is never forced;
  - adaptive size (linear decay with time to expiry, min 20% of the clip, no
    new adds inside 300 s), replenish when < 50% of the desired size rests;
  - selective taker: computed and logged, `executable=False`,
    `authorized=False`; no authorization path exists;
  - rewards: reported only if credited, never in EV;
  - STOP/HOLD with CANCEL of resting orders on loss stop, unknown loss state,
    stale or missing book/fair, crossed book, near expiry.
- Limits reused unchanged from `CONFIG_B`: $12/market, $5 worst loss,
  15 imbalance, 15 max clip, price bounds 0.05–0.95.
- `src/sports_winwin_shadow.py`: logs an `accumulation` field in the existing
  `WINWIN_SHADOW` line only when `SPORTS_WINWIN_SHADOW=1` **and**
  `SPORTS_WINWIN_ACCUMULATION=1`. With the flag off the outputs equal the
  golden file generated at 78a8e346 (`tests/test_sports_winwin_accumulation.py`).

## Engine wiring (read-only)

`src/pmus_sports_two_sided.py` passes `accum_inputs` to `WWS.shadow_pass`
only when `SPORTS_WINWIN_SHADOW=1` and `SPORTS_WINWIN_ACCUMULATION=1`
(`WWS.accum_on()`). `Engine._ww_accum_inputs` reads, without writing or fetching:

- fair band: the pass's `rn1_directional_prob` (quarantine-checked); age is
  the band's own `age_s` (the sportsbook path computes it). No age means
  STOP `stale_fair`; the international band carries no age, so it stops.
- book age: monotonic time since `step_market` received that exact BBO
  object (recorded only with both flags on); otherwise None, so STOP.
- expiry: NOT the venue `endDate` (game start + 14 d contract expiry).
  Game progress 0..1 comes from the cached venue live-event table
  (`pmus_event_progress`), or 0 before the stored game start. Otherwise
  HOLD `no_expiry_info`. No new adds with less than 15% of the game left;
  size decays below 50% remaining.
- loss: any new-exposure block of the pass (account_risk, total_cap,
  halt_new_exposure, shared_halt, submission_lock, daily loss, pilot,
  audit, pause) or today's halt record. STOP, with `block_reason` logged.
- resting orders: every open BUY per side, aggregated (qty-weighted price).
  The legacy B..F shadow keeps its last-order-wins map for flag-off parity.

With either flag off the engine path is identical to 39d2a822
(`tests/test_sports_winwin_engine_parity.py`, golden generated at 39d2a822).

## Step 1 — shadow (proposed)

1. Review the read-only input wiring above.
2. Run with `SPORTS_WINWIN_SHADOW=1 SPORTS_WINWIN_ACCUMULATION=1` on the
   existing observe-only shadow service, log only.
3. Collect per slate: action counts by reason, would-be quotes vs later
   public trades at or through that price (fill proxy, labelled shadow),
   floor and exposure trajectories, taker evaluations.
4. Exit criteria: no exceptions; zero order-path reads (existing AST/log-only
   tests); reasons distribution sane; no economic ranking until replay/live
   parity exists.

## Step 2 — bounded disarmed release (proposal only)

- An image at an exact SHA where the accumulation intent is computed in the
  order loop but submission stays disarmed (no order sent), proving the
  intent, exact-cancel targets and watchdog interaction match the shadow.
- Then, only on separate owner approval for that SHA: one market, one
  outstanding maker order, existing limits unchanged, no taker, no automatic
  relaunch, settlement audit of matched vs residual P&L with rewards separate.

No profitability claim is made. The haircut, size decay and replenish
thresholds are conservative placeholders, not fitted parameters.
