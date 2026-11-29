# Two signed requests a second: paste-ready configuration (29 Nov 2026)

**Not approved, not recommended yet (section 5). An owner setting.** The
rate default in code stays 1.0; every flag below is default off.

## 1. Egress facts (production service config, read 29 Nov by the coordinator)

| Fact | Value | Consequence |
|---|---|---|
| Region / replicas | us-east4-eqdc4a, 1 replica, runtime V2 | one address at a time, one Cloudflare location |
| Static outbound IP | not configured; IPv6 egress off | egress is the host's default shared pool for the region: **shared with unknown tenants, and it can change** |
| Would static outbound IPs help? | no: "no guarantee that the IPv4 addresses ... are dedicated. They may be shared with other customers" | the pessimistic basis is permanent on this host |
| Venue limit | 25 req/s per source IP and Cloudflare location, all keys, public and signed together; a 429 carries no attribution | our share of 25 is unknown |
| `PMUS_TWO_SIDED_SIGNED_RPS`, `PMUS_REQ_SCHED_*` | none set: 1/s, plain budget | - |
| `PMUS_SPRING_GATEWAY_RPS`, `PMUS_SPRING_GATEWAY_MAX_REQ` | set (values not read) | **they do not cap the sports bot's public reads.** They pace only the candidate-discovery helper in `pmus_spring_gateway_candidates` (`_Limited`); `Venue.gget` calls `http_get_json` directly, unpaced |
| Public reads, measured | 4.7/s at 4 markets, 7/s at 8 (plus the crypto feed). Window A (under 1 market active on average): 4.2/s = bbo 3.36, market spec 0.71, events 0.11, book 0.02 | a base of about 3 to 4/s that does not depend on tracked markets (candidate and study pricing) plus about 0.6/s a market; 80% is `GET /v1/markets/:slug/bbo` |

## 2. Variables

```
PMUS_TWO_SIDED_REQ_SCHED=1
PMUS_REQ_SCHED_ATOMIC_PLACE=1
PMUS_TWO_SIDED_SIGNED_RPS=2            # owner setting; code default 1.0
PMUS_TWO_SIDED_SIGNED_BURST=4          # unchanged
# cancels and safety reads: their own capacity, never spent by anything else
PMUS_REQ_SCHED_CANCEL_RESERVE=1
PMUS_REQ_SCHED_EMERGENCY_RPS=0.5
PMUS_REQ_SCHED_EMERGENCY_BURST=4
# any 429 (signed or public): back to 1/s for 15 min, and halve again each time
PMUS_TWO_SIDED_429_COOLDOWN_S=15       # unchanged
PMUS_REQ_SCHED_BACKOFF_RPS=1
PMUS_REQ_SCHED_BACKOFF_S=900
PMUS_REQ_SCHED_ADAPTIVE=1
PMUS_REQ_SCHED_ADAPTIVE_FLOOR_RPS=0.25
PMUS_REQ_SCHED_ADAPTIVE_RECOVER_S=300
PMUS_REQ_SCHED_ADAPTIVE_STEP_RPS=0.25
# this bot's whole share of the address (signed + public)
PMUS_REQ_SCHED_IP_RPS=12               # 8 markets; 14 at 12; 16 at 16
PMUS_REQ_SCHED_IP_RESERVE=0.2
PMUS_TWO_SIDED_PUBLIC_RPS_MAX=10       # 8 markets; 12 at 12; 14 at 16
# the extra second goes to completions, cancels and reads, not to a burst of openings
PMUS_REQ_SCHED_ROUTE_CAPS=POST /v1/order/preview=1,POST /v1/orders=1,GET /v1/orders/open=0.5
# unset: PMUS_REQ_SCHED_SHARED_URL (no service publishes the document yet)
```

## 3. Expected rates

Signed demand is set by the order flow, not by the budget: the budget only
decides how long requests wait.

| Markets | Signed req/s wanted (replay, as built) | ... with the private stream | Sent under stress at 2/s (simulation: every market re-pricing a third of passes) | Public req/s (measured 4 and 8; line beyond) | Other services, configured worst case | Total on the address, typical / stress | Share of 25 |
|---|---|---|---|---|---|---|---|
| 8 | 0.71 to 0.85 | about 0.46 to 0.60 | 2.7 | 7 | 3 | 11 / 13 | 44% / 52% |
| 12 | about 0.85 to 0.94 (interpolated) | about 0.60 to 0.69 | 2.7 | about 9.3 | 3 | 13 / 15 | 53% / 60% |
| 16 | 0.98 to 1.03 | about 0.73 to 0.78 | 2.7 | about 11.6 | 3 | 16 / 17 | 62% / 69% |

What 2/s changes in the simulation at 8 markets: completion latency median /
p90 1.0 / 1.0 s (2.15 / 2.4 s at 1/s atomic), pass time 7 s (18.5 s),
placements a pass +22%. It does not create fills.

## 4. Fail-closed conditions (all automatic)

| Condition | Effect |
|---|---|
| any HTTP 429, signed or public | 15 s cool-down (only cancels, safety and status reads go); then at most 1/s for 15 min; the adaptive ceiling halves (2 -> 1 -> 0.5 -> 0.25) and steps back 0.25/s per quiet 5 min; saved tokens dropped |
| the address bucket under its reserve | openings and research withheld; cancels, completions, status and public reads never |
| public reads above `PUBLIC_RPS_MAX` over 60 s | selection pauses; tracked markets unaffected |
| main bucket empty | openings deferred with nothing sent (atomic: no orphan preview); completions wait ahead of openings; a cancel waits at most 0.5 s then is sent |
| route cap reached | that route's openings wait or defer; cancels never capped |
| scheduler flag unset | the plain 1/s budget (`SIGNED_RPS` must be unset with it, or the plain budget runs at 2) |

Not covered by any setting: another tenant exhausting the address refuses
our cancels too. That exposure is already charged: the stop and the
unpaired ceiling count every resting bid as filled.

## 5. What production must show first

1. Scheduler + atomic + adaptive **at 1/s** for one armed step at 8 markets:
   zero 429, `overdraft.cancel` 0, `adaptive_ceiling_rps` null throughout.
2. The 7-day 429 count per hour per route for every service on this address
   read against own traffic: no 429 in an hour with own total under 5/s. One
   such hour means the counter is shared with a heavy tenant or the real
   limit is below 25, and 2/s stays off.
3. `gateway_requests.recent_rps` and `recent_by_route` at 8 markets with
   `PMUS_TWO_SIDED_PUBLIC_RPS_MAX` metering, so the caps above are set from
   a measurement, not a line.
4. A reason: completions waiting more than 5 s, or openings deferred more
   than 25%, at 1/s. If neither is seen, 2/s buys nothing.

Rollback: unset `PMUS_TWO_SIDED_SIGNED_RPS` (back to 1.0); the rest may stay.
