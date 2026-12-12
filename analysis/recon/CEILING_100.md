# Lifetime loss ceiling: $85 -> $100 (OFFLINE build, not deployed)

Owner approval (verbatim): "I explicitly approve increasing the lifetime loss
ceiling from $85 to $100. Keep every other capital, exposure, campaign, daily
and window loss limit unchanged. Preserve all historical losses and reserves.
Verify the new headroom after implementation."

## Commits

| Image | Base | Branch | Change |
|---|---|---|---|
| Publisher | `a019a45cb8a57dd2377e224d8c7ae4ad8ba16816` (dev/l5-publisher-recon-release) | `dev/l5-publisher-ceiling-100` | `src/l5_venue_authoritative.py` `AUTHORIZED_CEILING_USD` 85 -> 100; `src/l5_lane_allocation.py` `admit(authorized_ceiling=...)` default 85 -> 100 |
| A/B/C lane | `190b63755` (dev/l5-btc5m-profit-lock docs head; only docs/tests over release `fcd52313`) | `dev/l5-btc5m-abc-ceiling-100` | `src/l5_venue_authoritative.py` `AUTHORIZED_CEILING_USD` 85 -> 100 |

The exact commit SHAs are those at the head of each branch (see the push report /
`git log -1`). Owner approval for a deploy must name the exact SHA.

Nothing else changes: no daily halt, campaign, window, exposure, share or
reserve limit; no historical loss, ledger row or reserve is touched. The other
"85" occurrences in src/deploy/scripts are comments, statistics or price bands
(e.g. `85-95c`), not this ceiling. The halt watchdog (`src/l5_watchdog.py`,
`scripts/l5_halt_watchdog.py`) does not read the ceiling or
`L5_MAX_CUMULATIVE_LOSS_USD`; it needs no change.

## Required environment

The code constant is only the *authorized maximum*. The effective ceiling is
still the env value, and the publisher and the lane must agree
(`CEILING_DISAGREES_WITH_ACCOUNT_RISK` otherwise):

- publisher: `L5_MAX_CUMULATIVE_LOSS_USD=100`
- A/B/C lane: `L5_MAX_CUMULATIVE_LOSS_USD=100`

## Deploy order (each step needs owner approval for the exact SHA)

1. Watchdog check: confirm the running watchdog is healthy; no change needed.
2. Publisher: deploy the publisher SHA with `L5_MAX_CUMULATIVE_LOSS_USD=100`.
3. Verify the published block: `ceiling_usd == "100"`, no
   `CEILING_ABOVE_AUTHORIZED`, and headroom ~= 100 - 94.1821 = **+5.8179**
   (lifetime loss basis unchanged; any difference must be explained by new
   settled flows, not by a changed loss history).
4. Lane: deploy the A/B/C lane SHA with `L5_MAX_CUMULATIVE_LOSS_USD=100` only
   at campaign time. Until then the lane stays at its current image/env.

Order matters: a lane at 100 against a publisher at 85 fails closed with
`CEILING_DISAGREES_WITH_ACCOUNT_RISK`; a publisher env of 100 on the old
image refuses with `CEILING_ABOVE_AUTHORIZED`.

## Rollback

Set `L5_MAX_CUMULATIVE_LOSS_USD=85` on the lane and the publisher (lane
first), then redeploy the previous images (publisher `a019a45c`, lane
`fcd52313`) if wanted. A ceiling of 85 is accepted by the new images too, so
the env change alone restores the old limit. With loss 94.1821 > 85 the
account is then at the ceiling and every new add is refused (fail closed).
