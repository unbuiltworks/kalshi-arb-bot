# Signed-request budget: can the self-imposed 1 request a second be raised? (29 Nov 2026)

Development / research. **Nothing here changes a production value; the
budget stays the env knob `PMUS_TWO_SIDED_SIGNED_RPS`, code default 1.0,
unchanged.** Changing it is an owner decision. Request and fill figures from
the replay are OFFLINE / THEORETICAL; hole-corrected numbers only.

## Recommendation

Raise to **2 a second, not 5 or 10**, and only together with the scheduler's
protections, after one campaign at 1.0 that shows the public-read rate:

```
PMUS_TWO_SIDED_REQ_SCHED=1               # priority scheduler (needed for all below)
PMUS_TWO_SIDED_SIGNED_RPS=2              # owner decision (today 1.0)
PMUS_TWO_SIDED_SIGNED_BURST=4            # unchanged
PMUS_REQ_SCHED_EMERGENCY_RPS=1           # cancels + safety reads only; openings can never draw it
PMUS_REQ_SCHED_EMERGENCY_BURST=4
PMUS_REQ_SCHED_BACKOFF_RPS=1             # any 429 -> back to 1/s ...
PMUS_REQ_SCHED_BACKOFF_S=900             # ... for 15 min after the 15 s cool-down; each 429 restarts it
PMUS_REQ_SCHED_IP_RPS=15                 # signed + public reads from this bot, 60% of the documented 25/s
PMUS_REQ_SCHED_IP_BURST=30
PMUS_REQ_SCHED_IP_RESERVE=0.2            # openings withheld under 20% of the IP bucket
PMUS_REQ_SCHED_ROUTE_CAPS=POST /v1/orders=1,POST /v1/orders/batched=1,POST /v1/order/preview=1
# PMUS_REQ_SCHED_SHARED_URL=             # leave unset until a service publishes the document (below)
```

Why 2: it covers every moneyline market the two recorded slates contain
even without the stream and batching (657 opening orders an hour inside 80%
of the budget; all 84 games quoting place 536). 5 and 10 buy nothing until
spreads / totals / props exist, and they move this project's total toward
the venue's documented per-IP limit.

## Why it is 1 today

* 21 Nov, commit `920814fb4`: the sports bot got about 3 HTTP 429 a minute
  on its account read while its own research threads (combo study, combo
  maker RFQ polls) spent the same key. The limiter was created at 1.0 / burst
  4 so cancels and order status come first. The value was a choice, not a
  measured venue limit.
* 26 Sep, `l5_pmus_transport.RateLimiter` (l5-pmus-live, l5-btc5m-live):
  429s at "well over 1 request a second sustained and ~3.5/s with a full
  order envelope"; its default is 1.5 ("most of the 1.5 the venue
  tolerates").
* 28 Nov 16:33-18:04Z (release `9e6c2039f`, REQUEST_AUDIT_20261128.md): 41+
  HTTP 429, 16 account reads lost, 14 fill-list errors, while the bot made
  about **11,000 public gateway reads an hour (3 a second)** and the combo
  maker priced RFQ legs (a 21 Nov note records 19 requests a second from that
  loop). The signed rate was under 1/s by construction.
* Campaign 89 (`010af772`): 0.30 signed requests a second, 44,947 public
  reads in about 3.3 h (3.8 a second), **zero 429s**.

Reading: the 429s at "under 1 a second" were seen when this bot's PUBLIC
reads were bursting, not when its signed rate was high. That fits the venue's
rule that limits are per source IP, with public and signed requests leaving
from the same address. It is an inference from four observations; no 429 was
ever attributed to a route-by-route total. Campaign 87's 429 counts were not
available to this session.

## What the venue documents (docs.polymarket.us, keyless reads, 29 Nov)

| Item | Documented |
|---|---|
| General retail limit | **25 requests a second**, "enforced per source IP and Cloudflare location, so requests using different API keys from the same IP share counters" |
| Exceptions | `POST /v1/combos` + `POST /v1/rfqs` 1/s shared; `GET /v1/rfqs`, `/rfqs/quotes`, `/rfqs/trades`, `/rfqs/user-id` 1/s each; RFQ quote create / delete 400/s |
| Per-endpoint order limits (retail) | none listed beyond the general limit |
| Burst rule (retail) | none stated. The institutional page describes leaky buckets whose capacity equals the per-second rate, "not averaged over a 1-minute window" |
| Batches | "each batch order request counts once toward that method's rate limit, regardless of the number of operations" (stated for the institutional buckets: 50 req/s, 20 operations) |
| On a 429 | body `{"status": 429}`; "stop immediately, wait at least 1 second, then retry with exponential backoff". No `Retry-After` or `X-RateLimit-*` header (SDK `_retry.py`) |
| Penalties | none documented for REST beyond the 429 (FIX sessions get a 3 s lock) |
| Not a rate limit | orders not processed within 5 s are rejected ("Order Processing Max Delay Exceeded", formerly "Global Rate Limit Exceeded"); cancels are never rejected by it |
| Venue's own advice | replace `GET /v1/orders/open` / positions / balances polling with the private websocket; higher limits by request to support |
| Tier ladder from 1 Dec 2026 | institutional order entry only (Tier 1: 30 req/s insert, 90 cancel) |

## What shares the address and the key (from code; not measured)

| Service | Limiter | Signed load |
|---|---|---|
| Sports controller (this) | 1.0 / burst 4; cancels, status and the fill list never delayed | 0.30/s measured at 2 slots; **plus about 3.8 public reads a second** |
| l5-pmus-live | `PMUS_RPS` 1.5 / burst 4 for every venue request; order polls capped at 0.5/s; settlement read 10 s per market | up to 1.5/s |
| l5-btc5m-live | the same transport limiter (1.5); 5 s step, settlement poll 15 s | up to 1.5/s, mostly idle between windows |
| Watchdog | `GET /v1/orders/open` per sweep (about every 20 s), one cancel route | about 0.05/s |
| Ledger | reads other services' documents; no signed venue polling found in the files read | about 0 (not verified) |

Worst case by configuration today: 1.0 + 1.5 + 1.5 + 0.05 = about 4 signed a
second, plus this bot's public reads, about 8 a second in all against a
documented 25. Whether those services leave from one address, and whether
that address is shared with other tenants of the host, was not checked (no
access from here). **That is the one fact to establish before any raise.**

## What 2, 5 and 10 a second would support

`throughput/capacity_matrix.py budget` -> `REQUEST_BUDGET_20261129.txt`.
28 Nov CFB; signed cost per opening order 6.7 requests as built, 5.0 with
the stream and batching (order, cancel, reads, the periodic refresh);
budget used to 80%. "32-slot flow" = the 466 opening orders an hour 32
slots place. Live-scaled fills = orders x 5.2% (campaign 89), an
extrapolation.

| Budget | Opening orders an hour: as built / stream + batching | As a multiple of the 32-slot flow | Slots supportable (moneylines) | Live-scaled fills an hour | This project's worst-case total, req/s (signed + public at that size) | 429 risk |
|---|---|---|---|---|---|---|
| 1 (today) | 227 / 488 | 0.5x / 1.0x | about 9 / 32 | 12 / 25 | 4 signed + 4 to 7 public | observed: none in campaign 89 |
| **2** | 657 / 1,068 | 1.4x / 2.3x | every recorded moneyline (84 games place 536) / the same | 34 / 56 | 5 to 6 signed (with the emergency bucket) + 4 to 7 public = 9 to 13 | low if the address is ours alone; unknown otherwise |
| 5 | 1,947 / 2,808 | 4.2x / 6.0x | needs 4x to 6x more markets than moneylines | 101 / 146 | 9 signed + public growing with markets (about +0.1/s a market) = 15 to 20 | material: over half the documented limit before any burst |
| 10 | 4,096 / 5,708 | 8.8x / 12.3x | 9x to 12x | 213 / 297 | 14 signed + public = 20 to 25+ | high: at the documented limit |

On 21 Nov CFB the cost per order is 7.3 / 5.5 and the figures are within
10%; on CBB alone 6.9 / 5.1; on NBA/NHL there is nothing to send.

## Design: what protects emergency capacity (implemented, default off)

`src/pmus_request_scheduler.py`, on top of the priority scheduler
(`PMUS_TWO_SIDED_REQ_SCHED=1`); every setting is neutral unless set; 15 new
tests (40 in `tests/test_pmus_request_scheduler.py`).

| Protection | Setting | Behaviour (tested) |
|---|---|---|
| Reserved cancel / safety bucket | `PMUS_REQ_SCHED_EMERGENCY_RPS`, `_EMERGENCY_BURST` | A second bucket only cancels and safety reads draw from. After 400 rounds of opening, completion and status floods at 2, 5 and 10 a second it is still full, and 8 cancels go out at once with the main bucket empty. |
| Back-off on any 429 | `PMUS_REQ_SCHED_BACKOFF_RPS`, `_BACKOFF_S` | After the 15 s cool-down the main bucket refills at the back-off rate for the period; saved-up tokens are dropped; each further 429 restarts the clock; cancels still go. Unset = cool-down only, as before. |
| Per-route caps | `PMUS_REQ_SCHED_ROUTE_CAPS` | A bucket per route family. A capped opening is deferred; a cancel is never capped; a status read waits inside its cap and is never refused. |
| Source-IP budget | `PMUS_REQ_SCHED_IP_RPS`, `_IP_BURST`, `_IP_RESERVE` | Every signed request and every public gateway read draws one bucket; openings and research are withheld under the reserve; cancels, status reads and public reads are never held. A 429 on a public read cools the signed bucket too. |
| Cross-service state | `PMUS_REQ_SCHED_SHARED_URL`, `_SHARED_MAX_AGE_S` | A read-only document `{"cooling_until_utc", "rps_cap": {"sports": n}}`: another service's 429 or a published share slows this lane; a missing or stale document means the back-off rate. **No service publishes this document yet**; that side (the ledger service is the natural place) is not built. Until it is, the split between services is the static one: each service's own env rate. |

The scheduler itself: cancels and safety reads, then completions, then
openings, then status; hard for every class that can wait; a cancel waits at
most 0.5 s.

## What must be true before the owner raises it

1. Which address each service leaves from, and whether it is shared.
2. One campaign at 1.0 with `PMUS_TWO_SIDED_REQ_SCHED=1` and
   `PMUS_REQ_SCHED_IP_RPS=15`: `venue_requests.ip_public`, `ip_tokens` and
   `http_429_by_route` show the real total and that it stays far from 25.
3. Then 2.0 with the settings above. Success: zero 429 on any route for a
   full slate, `backoffs` 0, `overdraft.cancel` 0, `emergency_used` only on
   cancels. Any 429 returns the bot to 1/s by itself for 15 minutes; two
   such episodes in a campaign and the value goes back to 1.0.
4. 5 or 10 only if new market types need them and 2 has run clean; ask the
   venue for a stated allowance first (their documented route).

The private stream and batching reduce the need more than any raise: with
both, 32 moneyline slots use 0.75 to 0.77 a second at today's budget.
