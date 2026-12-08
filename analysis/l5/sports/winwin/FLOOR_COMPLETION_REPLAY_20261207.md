# Floor guard + completion replay on the real sports fills (7 Dec 2026)

Run: `python3 -I floor_completion_replay.py <sports_evidence>`. Result:
`floor_completion_replay_result.json`. The evidence dataset (1 Dec,
sanitized, built from read-only logs) is not committed.

- The AS-RUN row reproduces the venue-settled result from fills and settlement prices.
- **Floor guard** (Friday's PAYOFF_NO_QUANTITY expressed as a $1 unpaired cap
  with size-down-to-fit) halves the loss. It caps the worst market at -$1.00.
- **Selective completion** adds a little on top: 4 completions in 22-27 Nov and
  12 in 22-30 Nov. Touch data covers only 7 of 39 markets in 22-27 Nov (the
  c07 campaign logged no quotes). Completion is therefore a lower bound
  there.
- **No configuration is positive** at the 90% level: the best is FG + C96,
  -2.0c per contract [-11.2, +1.75] over 69 markets. The cap and the rules
  come from Friday, not from these fills, but the evidence is the same
  campaign family.
- Adverse selection: fills drift against us over minutes (markouts in
  `variant_compare_20261130_result.json`).
