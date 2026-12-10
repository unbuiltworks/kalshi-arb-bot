# BTC5m dynamic accumulation: risk proposal (NOT APPROVED)

Status: **proposal only. Not approved, not armed, not deployed.** Under CLAUDE.md "Authority", nothing here may be enabled without the owner's explicit approval, in their own words, for an exact commit SHA. This document is information, not approval.

Code: `src/l5_btc5m_dynamic_accum.py`, branch `dev/l5-btc5m-dynamic-accum-impl` (base `9e8d0074`). Master flag `L5_BTC5M_DYNAMIC_ACCUM`: **default unset, which means OFF**, and the code is then byte-identical to `9e8d0074` (see `tests/test_l5_btc5m_dynamic_accum.py`, the parity test). The module only runs when the flag is exactly `ON` **and** the existing campaign-document accumulation arm is on for that window.

## 1. Unresolved economics (read first)

- Held-out evidence (`analysis/l5/btc5m/dynamic_accum/DIAGNOSIS.md`, `FILL_CALIBRATION.md` on `dev/l5-btc5m-dynamic-accum`) shows **no positive conditional-on-fill acquisition edge**. The unconditional value is −0.002 [−0.029, +0.024] per contract. The fill-proxy value is −0.042 [−0.067, −0.016]. No score bucket has a positive point estimate.
- The default valuation is `CONSERVATIVE`: the minimum of the model estimate (q less the controller haircut) and the market mid less the measured 0.042 fill shortfall. A calibrated valuation is a member only if a calibrator is supplied, and none ships. Buying at the own-side bid, mid − bid ≈ 0.006 is below 0.042, so **CONSERVATIVE refuses essentially every add on real books**. The full-window executor test `test_full_window_default_valuation_never_adds` confirms that on the fixture book.
- `MODEL` valuation would admit adds, but its held-out conditional value is negative. Enabling it would **pay to measure**. It is not a profit strategy.
- No settled, source-accounted profit from dynamic accumulation exists. Every positive number in the tests comes from a **synthetic fixture valuation**, which proves mechanics only.

## 2. Proposed limits (separate values; all NOT approved)

Every limit is independent of the valuation, which can never override one. Each is applied as min(module value, existing Params/executor value). The existing caps, envelope, probe, window loss, $85 account ceiling and reservation all still bind on top at their current values.

| constraint | proposed value | where enforced |
|---|---|---|
| per-order clip | **$0.10** (`L5_BTC5M_DYNAMIC_ACCUM_CLIP_USD`, never above `clip_usd`) | `DACC_CLIP` |
| gross window expenditure ceiling (filled cost + resting commitments + queued + fees) | **$10.00** (`L5_BTC5M_DYNAMIC_ACCUM_GROSS_USD`, default 10) | `DACC_GROSS_CEILING` |
| unmatched notional | **$0.50** (`straddle_max_unmatched_usd`) | `DACC_UNMATCHED_CAP` |
| window worst-case loss (resting counted as cost with no payout) | **$0.50** (`straddle_max_window_loss_usd`) | `DACC_WINDOW_WORST_CASE` |
| campaign loss halt | **$2.00** (step `loss_room_usd`; a missing value fails closed) | `DACC_CAMPAIGN_LOSS_STOP` / `DACC_LOSS_ROOM_MISSING` |
| total exposure | **$5.00** (`max_exposure_usd`) | `DACC_EXPOSURE_CAP` |
| side cap | existing `straddle_max_side_usd` | `DACC_SIDE_CAP` |

In practice the $10 gross ceiling never binds before the $5 exposure cap or the $0.50 window worst case. It is a backstop.

Fail-closed inputs refuse any add and withdraw our own accumulation order by its exact id: p stale (> 5 s) or unreadable; book stale (> min(5 s, `stale_book_s`)) or unreadable; window clock; t_left < 45 s; recorder freshness (the recorder gate must be ON, ok, and age ≤ 30 s, fetched only when the flag is set); unreadable inventory or resting orders; invalid flag, config or valuation; any exception.

The module is maker-only: it posts at the own-side bid, never crosses, and the taker path is untouched (it still needs the existing three-switch grant, which is not enabled). One accumulation order rests at a time. Repeated adds and replenishment happen across steps.

## 3. Bounded live measurement package

**Not economically justified.** Run with the current limits and the default CONSERVATIVE valuation, the package would refuse every add. It would measure nothing and cost nothing.

The earliest package that could produce new evidence is a **paid measurement**, and it should go to the owner only as that. It is not proposed here as eligible:

- Scope: 24 alternating windows (12 ACCUMULATION arms) using the existing campaign document and arm.
- Flags: `L5_BTC5M_DYNAMIC_ACCUM=ON`, `L5_BTC5M_DYNAMIC_ACCUM_VALUATION=MODEL`, and the recorder gate ON.
- Limits: clip $0.05, gross $10 (backstop), unmatched $0.20, window worst case $0.20, campaign loss halt $1.00, exposure $5.00. Everything else stays at current values.
- Expected cost: about −0.04 per filled contract (the held-out fill-proxy value), on roughly 0.08 contracts per add and a few adds per window. That is on the order of $0.05–$0.50 for the campaign, hard-capped by the $1.00 halt.
- Measures: realized conditional-on-fill value per contract (settled), 30 s markout, and maker fill rate. This duplicates the markout design in `FILL_CALIBRATION.md`. Prefer that design if it runs first.
- Stop rule: no repeat without a positive settled result whose CI excludes zero.

Approval needed: the owner, in their own words, for the exact SHA. Nothing is armed by this document.
