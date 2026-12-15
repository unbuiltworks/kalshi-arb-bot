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
