# Frozen before held-out testing (owner direction, #251 comment 7533517228)

Flexible completion, two-tick split. Nothing below may change after this commit.

- Trigger: an unmatched leg exists (qty q, average cost a) and the existing 0.96 completion cap applies.
- Completion orders: q/3 at the cap price `0.96 - a`, and 2q/3 at the cap price minus 2 ticks (`0.94 - a`). Both are post-only maker bids, never above the cap, and every existing cap is unchanged.
- Each piece rests until it fills or the existing completion stop is reached. There is no repricing and no taker.
- In-sample source: 22 live windows on 2026-12-08, 16:35–17:25Z and 18:45–19:40Z. Those windows are excluded from validation.
- Validation data: any other window with tape or STEP data (2026-12-04, earlier 2026-12-08 sessions, 21:05Z if available). Strict and optimistic bounds, partial fills, missed completions, fees, tail.
- Pre-registered success: incremental net versus the baseline (all at cap) is greater than 0 under BOTH bounds on held-out windows, with no window worse than the baseline by more than one clip's pair margin and no new strand.
