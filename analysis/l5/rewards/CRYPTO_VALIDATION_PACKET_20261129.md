# Daily ETH/SOL/XRP validation packet — 29 Nov 2026 (NOT an authorization)

Prepared for the owner's request on PR #250 (29 Nov 02:20Z): a crypto validation packet
to sit beside the next six-hour sports campaign. **Result: no defensible configuration
fits. Nothing is armed, deployed or proposed for arming.** Everything below is modelled
from public books; venue-confirmed crypto fills are 0 and credited crypto rewards are $0.

## Correction to the 29 Nov minimum-viable analysis

`CRYPTO_MIN_VIABLE_20261129_RESULT.txt` (sections 1–2) did not apply the account's
minimum-liquidity gate (no new bid on a side whose best price shows fewer than 10
contracts; sports `d76224fa5`, enforced by the lane since `f304eb5c6`). Several of its
"viable" cases were quotes placed against dust orders at the best price. With the gate
applied, as the lane itself applies it, most of them disappear. The gated tables are in
`CRYPTO_MIN_VIABLE_GATED_20261129.txt` and supersede sections 1–2 of that file. Its probe
design (section 3) and venue questions (section 4) are unaffected.

## Market and window

| | |
|---|---|
| Programme | `crypto_alt_updown_1d_20261110`, $150/day stated, target 2,000 a side, max spread 0.05, DF 0.3 |
| Markets today | `cpceth-eth-updown-1d-2026-11-28-2200z`, `cpcsol-sol-…`, `cpcxrp-xrp-…` |
| Market window | 28 Nov 22:00Z → 29 Nov 22:00Z; the lane stops new quotes at 20:00Z (2 h cutoff) |
| Reward period | the Eastern day: 29 Nov 05:00Z → 30 Nov 05:00Z (per venue docs; unconfirmed for this programme) |
| Next market | `…-1d-2026-11-29-2200z`, from 29 Nov 22:00Z |
| Hourly markets | no liquidity programme; research only |

## Strongest observed opportunity (three samples, touch gate applied)

2 contracts a side (the existing clip). Share = fraction of the market's paying seconds.

| Sample | One tick back: ETH / SOL / XRP | Best price: ETH / SOL / XRP |
|---|---|---|
| 22 Nov 00:04–02:01Z | 0.042% / 0.011% / 0.031% | 0.160% / 0.082% / 0.244% |
| 22 Nov 03:30–03:50Z | 0.082% / 0.133% / 0.012% | 0.315% / 0.506% / 0.104% |
| 29 Nov 02:20–02:34Z (today) | not quotable / not quotable / 0.015% | not quotable / 0.033% / 0.093% |

- The strongest market is different in every sample (XRP, SOL, XRP), and today ETH was
  not quotable at all and SOL only 19% of the time at the best price.
- Largest share seen at the clip: 0.506% (SOL, best price, sample 2). Even if that market
  were paid from the whole $150 that is **$0.76 a day, under the $1.00 floor**.

## Minimum viable clip (conservative net > 0), touch gate applied

"whole" = the stated $150 in each market; "equal" = a third each. Neither is verified.

| | 22 Nov sample 1 | 22 Nov sample 2 | 29 Nov (today) |
|---|---|---|---|
| One tick back, whole | none up to 400 | SOL 25 | none up to 400 |
| One tick back, equal | none | none | none |
| Best price, whole | ETH 10, XRP 10, SOL 25 | ETH 5, SOL 5, XRP 25 | XRP 25 only |
| Best price, equal | XRP 25 | SOL 10 | none |

- **At the existing 2-contract clip nothing is positive in any sample, for any single
  market, under either hypothesis.** The one exception is three markets together at the
  best price with a programme-period floor under "whole", in sample 2 only ($1.39 against
  $0.44).
- The only configuration positive in all three samples is XRP at the best price, 25
  contracts a side, under "whole": +$3.00, +$0.01, +$0.38 a day. Under "equal" it is
  +$0.10, −$1.77, −$1.27. And today the tape's upper bound on fills against that bid is
  about 690 contracts a day, so the lane's fill-loss assumption (one fill a day) is far too
  light there.

## Payout discrimination

Unchanged from the probe design: `row amount / (150 × our share)` is 1.0 under "whole" and
0.33 under "equal". At the clip with the gate applied today's shares are 0.015–0.093%, so
the predicted rows are **$0.02–0.14 ("whole") against $0.01–0.05 ("equal")**. That is
distinguishable only if the venue lists rows of a few cents with cent precision, which is
unverified for crypto (asked on #251 and in the venue questions).

## Shared lifetime room

| | |
|---|---|
| Lifetime room reported by the owner | about $7.24 |
| Sports campaign stop, reserved in full | $6.50 |
| **Left for crypto** | **$0.74** |
| Crypto worst case, one market, 2 contracts a side | $1.00–1.44 (dear leg lost) — **does not fit** |
| Crypto worst case, one market, 1 contract a side | $0.50–0.72 — fits only while the dear leg costs under $0.74 |
| Aggregate resting, one market, 2 / 1 contracts | $1.98 / $0.99 |

Enforced in code since `eeffcfb8a`: the lane's risk budget is capped at the published
account loss room minus the sports stop (`crypto_shared_room`); with $7.24 and $6.50 it
sizes to one contract or nothing, and an unreadable room is zero. It was not assumed that
a $5 crypto stop fits beside a $6.50 sports stop: it does not.

One contract a side earns half the 2-contract share above: at most $0.38 a day even under
"whole", under the floor in every sample.

## Verdict

**No defensible configuration fits.** Three independent reasons, any one sufficient:

1. **Room.** $0.74 is left after the sports stop; the smallest 2-contract quote risks
   $1.00–1.44.
2. **Economics at the clip.** With the account's own liquidity gate, no single-market
   configuration at 2 contracts is positive in any sample under either allocation
   hypothesis.
3. **Unverified allocation.** Every positive case at any size needs "whole"; the lane's
   gate refuses openings until the allocation is evidence.

**What it would take (reported, not requested; neither limit is increased):**

| To run | Clip | Resting capital | Worst case | Lifetime room needed beside a $6.50 sports stop | Depends on |
|---|---|---|---|---|---|
| The 3-day distinguishing probe at the clip (information only, expected reward under the floor) | 2 | $2–6 a day | $1.5 / $2.9 / $4.4 on days 1–3 | $8.0 / $9.4 / $10.9 | venue listing sub-$1 rows; an explicitly authorized probe mode |
| The only all-samples-positive case (XRP, best price) | 25 | $24.50 | $12.75–17.75 | $19.3–24.3 | "whole" allocation being true; quoting at the best price; a fill-loss rate the tape contradicts |
| SOL, one tick back (sample 2 only) | 25 | $24.25 | $17.75 | $24.3 | "whole"; one sample |

## Disarmed release

- Candidate: PR #250 head (see the PR for the exact SHA and CI runs), sports `9e6c2039f`
  merged in. With no variables set the lane and its feed are off; with
  `PMUS_CRYPTO_REWARDS=1` alone it observes and records and can submit nothing.
- Armed or not, it currently opens nothing: the pool scope is unverified, the configured
  size is above the clip, and the shared room leaves less than one 2-contract leg.
- Recommended next step, at zero risk: run observation on the existing service through a
  full Eastern day so the share, the quotable time under the touch gate and the fill bound
  are measured over 24 hours instead of three samples totalling under three hours.
