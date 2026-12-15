# Pre-registration (written before any per-window autopsy or candidate result was produced)

Known at this point: only the stored aggregates (71 opened / 57 balanced / 14 one-legged; opening-only net -1.98 per 91,
SIMULATED) and the code of the opening state machine. Candidates fixed now; the baseline is `B_OPENING_ONLY`
(replay_ww.py: state machine ON, guard BOTH, so no later cycles) and every candidate is that arm plus one change.

| id | change | kind |
|----|--------|------|
| P1 | `fallback_deadline_s` 120 -> 240 (recovery evaluated for longer; 0.98 / 0.10 unchanged) | param |
| P2 | `fallback_retries` 1 -> 3 | param |
| P3 | `rung_margins` first rung 0.04 -> 0.02 (first maker completion rung at the existing completion ceiling 0.98) | param |
| P4 | P1 + P3 | param |
| P5 | `open_ticks_below` 2 -> 1 (opening nearer the touch; expected to be refused by the 0.96 pair ceiling on 1-tick spreads: reported for participation) | param |
| P6 | sequential / dearer-first / less-liquid-first placement | only if the autopsy shows placement order or timing is a cause (the live path is simultaneous all-or-nothing) |
| P7 | maker CHASE of the unfilled opening leg in OPENING_RECOVERY: post-only at min(light best bid, floor_cent(open_recovery_pair_cap - heavy avg)), i.e. all-in pair <= the existing 0.98, no taker fee | code, default OFF, only if P1-P5 do not help |

Acceptance (fixed now): a candidate is recommended only if, in BOTH fill models and in BOTH halves (H1 first 45 / H2
last 46), one-legged windows fall, opened windows do not fall, no approved limit is breached at any step, and the
paired net difference vs baseline is not negative beyond 1 se. Selling/unwinding does not exist in this lane and is
not a candidate. The opening band, the 0.98 recovery cap and the 0.10 max loss are not varied.

---

# Addendum: core acquisition study (written before any result of this addendum was produced)

Known at this point: REPORT.md of this directory (14 one-legged of 71, all refused by the 0.98 cap; uncapped
completion at the fill step would have left the 14 at -1.04 instead of -3.49). Nothing else.

**Census arms** (`core_acquisition.py`; the 71 windows the controller opened, at the controller's opening second t0;
0.50 shares a side, and 5 shares a side for depth only; maker fills THROUGH and QUEUE with 1 s latency; taker fills
walk the displayed levels; two execution variants: IDEAL = book of the decision second, REAL = book one second later
plus one tick; fee 0.11 x q x p x (1-p) per order rounded to the nearest cent (C103 charged 0.01 on 0.5 @ 0.39), with
the round-up variant as a sensitivity):

- A   maker/maker at bid-2 (pair <= 0.96), taker recovery of the other leg only at all-in <= 0.98, to t0 + 120 s.
- B   taker both legs at t0.
- C   as A with recovery cap 1.00 / 1.02 / 1.04 / 1.06 / 1.10 / none.
- D   maker both for N = 5 / 10 / 20 s, then taker every unfilled leg, cap 1.02 / 1.06 / none, retried to t0 + 120 s.
- E   taker one leg at t0 (E-cheap: the lower ask; E-dear: the higher ask), maker the other at bid-2, taker it after
      N = 5 / 10 / 20 s, no cap.

**Controller arms** (`replay_open.py`; production controller): opening-only and the C104 accumulation setting
(`L5_BTC5M_WW_INVENTORY=ON`, `{"risk_budget_usd": "0.05"}`), each with `L5_BTC5M_MH_OPEN_RECOVERY_PAIR_CAP` 0.98 /
1.02 / 1.06 / 1.12 (1.12 is the code bound), fill models THROUGH_L1 / QUEUE_L1 (primary, because REPORT.md showed the
5 s blackout is an artifact) and THROUGH / QUEUE for 0.98, 1.06 and 1.12.

**Reading rule, fixed now:** "offsets the taker cost" means the paired net difference vs A over the 91 windows is
positive by more than 1 se in both maker fill models under the REAL execution variant, and not negative in either
half. Break-even core cost = 1 + (measured value per opened window available to pay for it) / 0.50. The accumulation
value is the paired difference (C104 setting - opening-only) at the same recovery cap; if it is not positive by more
than 1 se it is reported as not available to fund a premium.

---

# Addendum 2: component matrix (written before any result of addendum 1 or 2 was produced)

Whole-window settled net over the 91 windows, components individually and together.

- C0 core only. Two cores: (i) REAL-B = both asks crossed at t0, one second later plus one tick, nearest-cent fee
  (the guaranteed two-sided method; the 71 windows the controller opens); (ii) the same core in EVERY window with a
  two-sided book (t0 = first step second >= 5 with both asks in 0.05..0.95), reported as ALL91.
- C1 / C2 / C3 real controller, planner default / `risk_budget_usd` 0.05 / the largest budget and clip the parameter
  bounds admit, each as the paired difference vs opening-only at the same recovery cap (0.98 and 1.12). The real
  controller cannot be handed a guaranteed core, so these are measured on the windows whose core balanced.
- C4 census model of CONTINUOUS TWO-SIDED MAKER QUOTING WITH REPLENISHMENT (behaviour the current controller does
  not implement). After the core, every 5 s step until 30 s before the end: one resting post-only bid per side at
  that side's best bid - k ticks (k = 1, 2, 3), size q (0.25, 0.50), re-priced when the target moves, replenished at
  the next step after a fill; maker fills THROUGH and QUEUE with 1 s latency. A quote is placed only if, with it
  filled, the approved limits hold: per-side cost <= 1.20, total cost <= 2.00, cost of the unmatched excess <= 0.40,
  worst-case settlement loss <= 0.50. Inventory rules:
    R0 limits only;
    R1 R0, and the heavier side is not quoted while (price of its newest unmatched lot + the lighter side's best
       bid) > 1.00;
    R2 R0, and while the imbalance is >= one clip the heavier side is not quoted and the lighter side is quoted one
       tick closer (k - 1, never above its best bid).
- C5 = C4 + selective taker: at a step, if shares are unmatched and (price of the newest unmatched lot + lighter
  side's ask + fee per share) <= X (0.98, 1.00, 1.02), cross for min(excess, q); REAL execution.
- Adverse selection of the C4 maker fills: settlement value - price per share, by side state at the fill (side's bid
  below / at-or-above its t0 bid), by seconds into the window (0-60, 60-120, 120-180, 180-270) and by UP / DOWN.

No arm is selected or tuned after results; the full grid is reported. Anything added later is marked POST HOC.
