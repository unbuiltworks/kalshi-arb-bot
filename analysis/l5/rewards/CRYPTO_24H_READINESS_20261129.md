# Crypto daily reward lane — 24-hour live-validation readiness (29 Nov 2026)

Answers the owner's 03:28Z request on PR #250. Everything here is MODELLED from existing
observations (three recorded samples, `CRYPTO_VALIDATION_PACKET_20261129.md`); venue-confirmed
crypto fills are 0 and credited crypto rewards are $0. Nothing is armed, deployed or changed
on Railway. Deploying, arming, any clip or cap increase and any extra loss allowance still
need the owner's explicit approval.

## 1. Status in one paragraph

The code is ready for a disarmed release and, as of this commit, has an off-by-default
payout-probe mode with a hard cumulative cap. It is **not** ready to earn: at the 2-contract
clip the predicted reward is cents a day, under the venue's $1.00 payment floor, so a probe
at today's limits is expected to produce **no reward row** and therefore cannot identify the
payout rule. The zero-risk route to the same answer is the venue question (does the pool
split per market, and are sub-$1 accruals listed?).

## 2. Earliest feasible daily window

| | |
|---|---|
| Reward day | midnight–midnight Eastern = 05:00Z–05:00Z |
| Earliest full reward day | **Mon 30 Nov** (05:00Z 30 Nov → 05:00Z 1 Dec) |
| Market quoted | `cpc{sol,xrp,eth}-…-updown-1d-2026-11-30-2200z` until 20:00Z (2 h cutoff), then the next day's market once the feed lists it |
| Needed before 05:00Z 30 Nov | (a) sports owner approves a release SHA; (b) disarmed deploy and one clean heartbeat; (c) watchdog checked against the venue's open orders; (d) volume has 60 MB free for the tape; (e) signed approval document incl. the probe terms; (f) loss room (section 5) |
| If any of those slips | the window moves one Eastern day; a part-day start is allowed but makes the share estimate noisier |

## 3. Probe mode (new, off by default)

`PMUS_CRYPTO_PROBE = {"id", "since", "days": {"<ET day>": ["sol", …]}, "max_cum_fill_usd"}`

- Waives **only** the pool-scope / payout-floor test, for the scheduled markets on their
  scheduled Eastern day. Clip, final gate, 10-contract touch gate, pair cap, shared loss
  room, loss budget, daily halt, safety latch, feed freshness and all three arming keys
  bind as before.
- Must be repeated exactly in the signed approval document; any difference, or an
  unreadable probe, disarms the lane (`approval_mismatch:probe`, `probe_invalid:…`).
- Code constants: at most 3 days, at most $10 cumulative.
- Proposed schedule (unchanged design): day 1 SOL; day 2 SOL + XRP; day 3 SOL + XRP + ETH.

## 4. Hard cumulative exposure, replenishment included

The cap counts every opening dollar filled since the probe began (first quotes and every
re-quote after a fill or cooldown) plus everything resting opening bids could still fill,
on **both** sides of every market. A new opening that would pass it is refused
(`probe_cum_exposure`). An opening leg cannot lose more than it cost and a completion
cannot add loss, so total probe loss before fees ≤ the cap.

| Day | Markets | Resting, both sides, 2 contracts | Dear-leg worst case (cumulative) |
|---|---|---|---|
| 1 | SOL | ≈ $1.98 | $1.5 |
| 2 | SOL, XRP | ≈ $3.96 | $2.9 |
| 3 | SOL, XRP, ETH | ≈ $5.94 | $4.4 |

Proposed `max_cum_fill_usd`: **$6.00** — enough to rest all three markets on day 3 with no
replenishment after a fill (each fill permanently uses cap). A day-1-only probe needs $2.00.

## 5. Shared risk allocation

| | |
|---|---|
| Lifetime loss room reported | ≈ $7.24 |
| Sports stop, reserved in full | $6.50 |
| Left for crypto | **$0.74** — under one 2-contract leg ($1.00–1.44) |
| Room needed beside the sports stop | $8.0 / $9.4 / $10.9 for days 1 / 2 / 3 |

The probe does not waive this (tested). With today's room it places nothing. Running it
needs either an extra loss allowance of about $0.8 (day 1 only) to $3.7 (all three days),
or a smaller sports reservation — both the owner's decision, neither assumed.

## 6. Payout-identification criteria

For each market and Eastern day: `R = venue reward row ÷ ($150 × our modelled time-weighted share)`,
share replayed from the tape.

| Observation | Conclusion |
|---|---|
| R in 0.8–1.2 | pool is per market ("whole") |
| R in 0.27–0.40 | pool is split equally across the three markets |
| Row present, R elsewhere | undetermined; report the row and the share, change nothing |
| No row 7 business days after the day (5 to calculate + 2 to credit) | undetermined — **not** evidence for either rule, because rewards under $1.00 are not paid |

Predicted rows at the clip: $0.02–0.14 ("whole") or $0.01–0.05 ("equal"). Both are under
the floor, so the expected outcome is the last line. The probe identifies the rule only if
the venue lists sub-$1 accruals with cent precision (unverified; asked on #251), or at a
size that clears the floor (share ≥ 0.67% "whole", ≥ 2% "equal" — far above the clip).

## 7. Still open before any money-capable step

1. Sports owner's review and an approved disarmed release SHA.
2. Watchdog against actual venue open orders; volume free space; production heartbeat.
3. Venue answers on pool scope and sub-$1 rows.
4. Owner decisions: loss allowance for a probe, probe cap, and whether to run a probe that
   is expected to return "undetermined".
